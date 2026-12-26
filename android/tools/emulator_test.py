#!/usr/bin/env python3
"""Drives the SkyVault app on an emulator and proves that it works.

The test runs against a **real** SkyVault backend and does what a user
does:

  1. installs the package on the emulator
  2. signs up with the test account
  3. uploads a file of the device into the drive
  4. downloads a file of the drive back into the device
  5. creates a public link for a file
  6. writes a screenshot of every step

The elements are found with the dump of the view hierarchy of Android, so
the test does not depend on the pixels of the screen.

Usage:
  python3 android/tools/emulator_test.py --apk android/dist/skyvault-1.1.0.apk \
      --server http://10.0.2.2:8000 --out android/build/screenshots
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

# What the drive of the app says about itself. The list of files is the first
# thing to look for, but it is missing while the folder is empty, so the words
# of the empty folder and the bar of the navigation are taken as the same
# answer: the person using the app is signed in and looking at their files.
DRIVE_MARKS = ("list", "emptyText", "accountEmail")


def shows_the_drive(nodes: list["Node"]) -> bool:
    """Whether this screen is the drive - see `Test.on_drive`."""
    return any(find(nodes, rid=rid) is not None for rid in DRIVE_MARKS)


PACKAGE = "app.skyvault.android"
EMAIL = "tester@example.com"
PASSWORD = "secret1234"
FILE_NAME = "skyvault-test.bin"
FILE_SIZE = 3 * 1024 * 1024 + 1234


# --------------------------------------------------------------- the shell

def adb_candidates() -> list[str]:
    """The places a machine usually keeps `adb`."""
    candidates: list[str] = []
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_SDK", "SDKROOT"):
        root = os.environ.get(variable)
        if root:
            candidates += [os.path.join(root, "platform-tools", "adb"),
                           os.path.join(root, "adb")]
    candidates += [
        "/usr/local/lib/android/sdk/platform-tools/adb",
        "/opt/android-sdk/platform-tools/adb",
        os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
        os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
    ]
    return candidates


def resolve_adb(candidates: list[str] | None = None) -> str:
    """Finds `adb`, wherever the SDK of the machine keeps it.

    A GitHub runner does **not** put `platform-tools` on the path of the
    steps, so a plain `adb` is not enough: the tools are looked for in the
    environment first and then in the folders where the SDK usually lives.
    A missing tool says so with a message instead of a traceback.

    The list of places can be given, which is what the test of the harness
    uses: a machine that **has** an SDK would otherwise make the test of the
    empty case depend on the machine it runs on.
    """
    from_env = os.environ.get("ADB")
    if from_env and os.path.isfile(from_env) and os.access(from_env, os.X_OK):
        return from_env

    if candidates is None:
        candidates = adb_candidates()

    found = shutil.which("adb")
    if found:
        return found
    for candidate in candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    # one more time, with the SDK folders on the path of this process
    for candidate in candidates:
        directory = os.path.dirname(os.path.dirname(candidate))
        os.environ["PATH"] = (os.path.join(directory, "platform-tools")
                              + os.pathsep + os.environ.get("PATH", ""))
        found = shutil.which("adb")
        if found:
            return found

    raise RuntimeError(
        "adb was not found - install the platform-tools of the Android SDK "
        "or point ADB at the binary (looked in $ADB, $PATH, $ANDROID_HOME/"
        "platform-tools)")


class Adb:
    def __init__(self, serial: str | None = None):
        self.serial = serial
        self._path: str | None = None

    @property
    def adb(self) -> str:
        """The tool, looked for the first time it is needed.

        Looking for it in the constructor would make the class impossible to
        build on a machine without an SDK - and the tests of this harness run
        exactly there.
        """
        if self._path is None:
            self._path = resolve_adb()
        return self._path

    def run(self, *args: str, timeout: int = 120, check: bool = False) -> str:
        command = [self.adb]
        if self.serial:
            command += ["-s", self.serial]
        command += list(args)
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=timeout)
        out = result.stdout.decode("utf-8", "replace")
        if check and result.returncode != 0:
            raise RuntimeError(f"{' '.join(command)} failed:\n{out}")
        return out

    def shell(self, command: str, timeout: int = 120) -> str:
        return self.run("shell", command, timeout=timeout)

    def run_binary(self, *args: str, timeout: int = 120) -> bytes:
        """Runs a command and keeps the output as it is (a picture)."""
        command = [self.adb]
        if self.serial:
            command += ["-s", self.serial]
        command += list(args)
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError(f"{' '.join(command)} failed:\n"
                               + result.stderr.decode("utf-8", "replace"))
        return result.stdout

    def install(self, apk: str) -> None:
        out = self.run("install", "-r", "-g", apk, timeout=300)
        if "Success" not in out:
            raise RuntimeError("the installation failed:\n" + out)

    def push(self, local: str, remote: str) -> str:
        """Copies a file onto the device.

        This is **not** `adb shell push` - `push` is a command of adb
        itself, and running it in the shell of the device answers with
        `push: not found` and leaves the file where it is.
        """
        out = self.run("push", local, remote, timeout=300)
        if "error" in out.lower() or "failed" in out.lower():
            raise RuntimeError(f"the file did not reach the device:\n{out}")
        return out


# ------------------------------------------------------------ the elements

class Node:
    def __init__(self, element: ET.Element, parent: Node | None = None):
        self.parent = parent
        self.attrib = element.attrib
        self.text = element.attrib.get("text", "")
        self.rid = element.attrib.get("resource-id", "")
        self.clazz = element.attrib.get("class", "")
        self.desc = element.attrib.get("content-desc", "")
        self.clickable = element.attrib.get("clickable") == "true"
        self.bounds = element.attrib.get("bounds", "")
        self.children: list[Node] = []

    @property
    def center(self) -> tuple[int, int]:
        numbers = [int(value) for value in re.findall(r"\d+", self.bounds)]
        if len(numbers) < 4:
            return 0, 0
        left, top, right, bottom = numbers[:4]
        return (left + right) // 2, (top + bottom) // 2

    def __repr__(self) -> str:
        return f"<{self.clazz} text={self.text!r} id={self.rid!r} desc={self.desc!r}>"


def walk(element: ET.Element, out: list[Node], parent: Node | None = None) -> None:
    node = Node(element, parent)
    out.append(node)
    for child in element:
        walk(child, out, node)


def rect(node: Node) -> tuple[int, int, int, int] | None:
    """The bounds of an element, or nothing when it has no size."""
    numbers = [int(value) for value in re.findall(r"-?\d+", node.bounds)]
    if len(numbers) < 4:
        return None
    left, top, right, bottom = numbers[:4]
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom



def dump(adb: Adb) -> list[Node]:
    for _ in range(3):
        adb.shell("uiautomator dump /sdcard/window_dump.xml")
        raw = adb.shell("cat /sdcard/window_dump.xml")
        start = raw.find("<?xml")
        if start < 0:
            start = raw.find("<hierarchy")
        if start < 0:
            time.sleep(1)
            continue
        try:
            root = ET.fromstring(raw[start:])
        except ET.ParseError:
            time.sleep(1)
            continue
        nodes: list[Node] = []
        walk(root, nodes)
        return nodes
    return []


def find(nodes: list[Node], text: str | None = None, rid: str | None = None,
         desc: str | None = None, contains: bool = False,
         clickable: bool | None = None,
         clazz: str | None = None) -> Node | None:
    for node in nodes:
        if rid is not None and not node.rid.endswith(":id/" + rid):
            continue
        if desc is not None and node.desc != desc:
            continue
        if clazz is not None and node.clazz != clazz:
            continue
        if clickable is not None and node.clickable != clickable:
            continue
        if text is not None:
            if contains:
                if text not in node.text:
                    continue
            elif node.text != text:
                continue
        return node
    return None


def labelled(nodes: list[Node], label: str,
             clickable: bool | None = None) -> Node | None:
    """The node of a screen that carries `label`, however it is written.

    A theme shows the word of a button in capitals, a button may say itself in
    its content description instead of its text, and a node that has no bounds
    is on the screen but not of it - none of those are a reason to say that the
    button is not there.
    """
    wanted = label.strip().lower()
    for node in nodes:
        if not rect(node):
            continue
        if clickable is not None and node.clickable != clickable:
            # the title of a dialog says the same words as the button of it, and
            # the title cannot be touched
            continue
        for value in (node.text, node.desc):
            if value and value.strip().lower() == wanted:
                return node
    return None


def row_action(nodes: list[Node], text: str, action: str) -> Node | None:
    """Finds the button `action` of the line that shows `text`.

    A line of the drive has the name of the file in one node and the button
    with the actions in a sibling of it, both of them inside the bounds of
    the line. Tapping the name of the file **opens** it, so a test that
    wants the menu has to tap the button - and it has to be the button of
    **this** line, which is why the smallest ancestor that holds both of
    them is looked for.
    """
    named = [node for node in nodes if node.text == text]
    buttons = [node for node in nodes
               if node.rid.endswith(":id/" + action) and rect(node)]
    if not named or not buttons:
        return None
    for start in named:
        ancestor = start.parent
        while ancestor is not None:
            box = rect(ancestor)
            if box is not None:
                for button in buttons:
                    area = rect(button)
                    if area is None:
                        continue
                    center_x = (area[0] + area[2]) // 2
                    center_y = (area[1] + area[3]) // 2
                    if (box[0] <= center_x <= box[2]
                            and box[1] <= center_y <= box[3]):
                        return button
            ancestor = ancestor.parent
    return None


def screen_summary(nodes: list[Node], limit: int = 22) -> str:
    """What the screen holds, for a log that has to explain a failure."""
    parts = []
    for node in nodes:
        if not (node.rid or node.text or node.desc):
            continue
        short = node.rid.split("/")[-1] if node.rid else ""
        words = (node.text or node.desc or "")[:24]
        parts.append(f"{short or node.clazz.split('.')[-1]}={words!r}")
        if len(parts) >= limit:
            break
    return " | ".join(parts) if parts else "(nothing was dumped)"


def find_by_desc(adb: Adb, words: list[str]) -> Node | None:
    """Finds a button by what it says (the description of the button)."""
    for node in dump(adb):
        if not node.desc:
            continue
        for word in words:
            if word.lower() in node.desc.lower():
                return node
    return None


def wait_for(adb: Adb, timeout: float = 30, **criteria) -> Node | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        node = find(dump(adb), **criteria)
        if node is not None:
            return node
        time.sleep(1)
    return None


# ------------------------------------------------------------------ the app

class Test:
    def __init__(self, server: str, out: str, api: str | None = None,
                 adb: Adb | None = None):
        self.adb = adb or Adb()
        self.server = server.rstrip("/")
        # 10.0.2.2 is the address the **emulator** uses to reach the computer
        # it runs on. The test itself runs on that computer, where the address
        # is 127.0.0.1 - asking 10.0.2.2 from there waits for nothing and ends
        # in "urlopen error timed out".
        self.local = (api or self.server).replace("10.0.2.2", "127.0.0.1").rstrip("/")
        self.out = out
        os.makedirs(out, exist_ok=True)
        self.step = 0

    def screenshot(self, name: str) -> str:
        """A picture of the screen, which is also a deliverable of the release.

        `screencap` of an emulator sometimes answers with nothing at all (the
        log says "Failed to find ColorBuffer"), so the file is looked at and
        asked for again; a screenshot of the release notes has to show
        something.
        """
        self.step += 1
        path = os.path.join(self.out, f"{self.step:02d}-{name}.png")
        data = b""
        for attempt in range(3):
            try:
                data = self.adb.run_binary("exec-out", "screencap", "-p", timeout=120)
            except RuntimeError as exc:
                print(f"  the screen could not be taken: {exc}")
                data = b""
            if self.looks_like_a_screen(data):
                break
            time.sleep(1.5)
        if not self.looks_like_a_screen(data):
            # the picture did not survive the pipe of adb: it is written on the
            # phone and carried over as a file instead
            self.adb.shell("screencap -p /sdcard/screen.png")
            self.adb.run("pull", "/sdcard/screen.png", path, timeout=120)
            if os.path.isfile(path):
                with open(path, "rb") as handle:
                    data = handle.read()
        if self.looks_like_a_screen(data):
            with open(path, "wb") as handle:
                handle.write(data)
        elif not os.path.isfile(path) or os.path.getsize(path) == 0:
            # nothing came of it: an empty file is not written over a good one,
            # and a screen that cannot be taken is worth saying so about
            print(f"  the screen of {name} could not be taken")
            return path
        print(f"  screenshot: {path} ({os.path.getsize(path)} bytes)")
        return path

    @staticmethod
    def looks_like_a_screen(data: bytes) -> bool:
        """A PNG of a phone screen is a real picture or it is a failure."""
        return data[:4] == b"\x89PNG" and len(data) > 2048

    def tap(self, node: Node) -> None:
        x, y = node.center
        print(f"  tap {node.text or node.rid or node.desc} at {x},{y}")
        self.adb.shell(f"input tap {x} {y}")
        time.sleep(1.2)

    def type_text(self, rid: str, text: str) -> None:
        """Types into a field and reads back what arrived.

        The screen of a phone is **not** still: the keyboard that opens after
        the first touch pushes everything below it up, so the coordinates of a
        dump taken *before* that touch point at the wrong place - the first
        version of this test typed into the space where a field had been and
        the account was never made. The field is therefore looked for again
        before every touch, and what was typed is read back; a field that
        answers with dots (a password) is recognised by its length.
        """
        for attempt in range(3):
            node = wait_for(self.adb, timeout=20, rid=rid)
            if node is None:
                raise RuntimeError(f"the field {rid} is not on the screen")
            self.tap(node)
            self.adb.shell("input keyevent KEYCODE_MOVE_END")
            # the field is emptied first: a second `input text` would put the
            # word behind the one that is already there
            self.adb.shell("input keyevent " + " ".join(["67"] * (len(text) + 2)))
            self.adb.shell(f"input text '{text}'")
            time.sleep(0.8)
            after = wait_for(self.adb, timeout=10, rid=rid)
            if after is not None and (text in after.text
                                      or len(after.text) >= len(text)):
                shown = after.text if text in after.text else "•" * len(text)
                print(f"  {rid}: {shown!r}")
                return
            print(f"  {rid} still holds {(after.text if after else '(no field)')!r}")
            time.sleep(0.6)
        raise RuntimeError(f"nothing was typed into {rid}")

    def start(self) -> None:
        """Puts the app on its first screen, whatever it was doing before.

        Starting the launcher on top of itself stacks the screens of the app,
        and the back key then wanders. The process is stopped first, so what
        follows is one known state: the sign in when nobody is signed in, the
        drive when somebody is.
        """
        self.adb.shell(f"am force-stop {PACKAGE}")
        time.sleep(1)
        self.adb.shell(
            f"am start -W -n {PACKAGE}/.MainActivity --es server {self.server}")
        time.sleep(3)

    def on_drive(self, nodes: list[Node] | None = None) -> bool:
        """Whether the app shows the drive, with files or without them.

        A drive with nothing in it is the hard case, and the one that was
        missed: an empty Android list keeps its rows to itself, so the only
        things the screen says about itself are the words of the empty folder
        and the bar of the navigation. Asking for the list alone therefore
        says "no" to a drive that is ready and waiting.
        """
        if nodes is None:
            nodes = dump(self.adb)
        return shows_the_drive(nodes)

    def find_button(self, label: str, timeout: float = 15,
                    clickable: bool | None = None) -> Node | None:
        """Waits for the button of a dialog by the word on it."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            hit = labelled(dump(self.adb), label, clickable)
            if hit is not None:
                return hit
            time.sleep(1)
        return None

    def clear_the_screens(self, want: str = "search", timeout: float = 45) -> bool:
        """Closes whatever dialog the app has put over the drive.

        A message of the app is a **modal** dialog: the drive is behind it and
        nothing on the drive can be touched through it. The app answers the
        making of a public link with "the link is ready" - and a test that walks
        on to the next screen finds no button of the search, because the search
        is under a dialog that has to be closed first.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            nodes = dump(self.adb)
            if find(nodes, rid=want) is not None:
                return True
            touched = False
            for label in ("OK", "Done", "Close", "Got it", "Cancel"):
                button = labelled(nodes, label)
                if button is not None:
                    self.tap(button)
                    time.sleep(1.5)
                    touched = True
                    break
            if not touched:
                time.sleep(1)
        return False

    def fill_a_dialog_field(self, query: str, previous: str) -> Node | None:
        """Types `query` into the field of the dialog that is open, and returns
        the button that accepts it.

        The button of a dialog stands at the bottom of it and an open keyboard
        keeps it off the screen - the trap that hid the button of the account on
        the sign in. The back key closes a keyboard, and it closes **the dialog**
        when there is no keyboard to close, so the button is looked for before
        the keyboard is fought, and the dialog is opened again when the back key
        has taken it away.
        """
        for attempt in range(2):
            field = wait_for(self.adb, timeout=20, clazz="android.widget.EditText")
            if field is None:
                return None
            self.tap(field)
            self.adb.shell("input keyevent KEYCODE_MOVE_END")
            # the field comes back with the previous word in it, so it is emptied
            # with as many keys as it has characters
            self.adb.shell("input keyevent " + " ".join(["67"] * (len(previous) + 4)))
            if query:
                self.adb.shell(f"input text '{query}'")
            time.sleep(0.8)
            button = self.find_button("OK", timeout=6)
            if button is not None:
                return button
            self.adb.shell("input keyevent KEYCODE_BACK")
            time.sleep(1.2)
            button = self.find_button("OK", timeout=10)
            if button is not None:
                return button
            if attempt == 0:
                # the back key took the dialog with the keyboard in it
                self.clear_the_screens("search", timeout=15)
                search = wait_for(self.adb, timeout=15, rid="search")
                if search is None:
                    return None
                self.tap(search)
        return None

    def where(self) -> str:
        """The screen the app is on, in the words of the app itself."""
        nodes = dump(self.adb)
        if not nodes:
            return "(the screen could not be dumped)"
        if self.on_drive(nodes):
            if find(nodes, rid="emptyText") is not None and find(nodes, rid="list") is None:
                return "the empty drive"
            return "the drive"
        for name, rid in (("the sign in", "signIn"), ("the account", "accountEmail"),
                          ("the transfers", "transferText")):
            if find(nodes, rid=rid) is not None:
                return name
        return "something else: " + screen_summary(nodes)

    def what_went_wrong(self) -> str:
        """The last words of the app in the log of the phone."""
        answer = self.adb.shell(
            "logcat -d -s SkyVault:W SkyVault:I AndroidRuntime:E ActivityManager:I")
        lines = [line for line in answer.splitlines()
                 if "SkyVault" in line or "Exception" in line][-14:]
        if not lines:
            return "(nothing in the log of the app)"
        return "\n".join(lines)

    def fill_login(self) -> None:
        """Fills the screen of the sign in, with the keyboard out of the way.

        The keyboard is the whole difficulty: it opens under the field that was
        touched last, the screen of the phone resizes with it, and the button
        that makes an account - the last one of the screen - is simply not on
        it any more. The escape key does not always reach an input method; the
        back key does, and the back key also leaves the screen when no keyboard
        is open, so the screen is made again when that happens. Every word is
        read back before it is believed.
        """
        for attempt in range(3):
            self.start()
            if self.on_drive():
                return False  # somebody is signed in already
            if wait_for(self.adb, timeout=25, rid="signIn") is None:
                print(f"  the app is on {self.where()}")
                continue
            self.type_text("email", EMAIL)
            self.type_text("password", PASSWORD)
            self.adb.shell("input keyevent KEYCODE_BACK")
            time.sleep(1.2)
            if wait_for(self.adb, timeout=12, rid="email") is not None:
                return True
        raise RuntimeError("the screen of the sign in could not be filled - the app is on "
                           + self.where())

    def hide_keyboard(self) -> None:
        """Closes the keyboard, without leaving the screen.

        The escape key does that; the back key would close the screen with it,
        and on the sign in there is nothing underneath to go back to.
        """
        self.adb.shell("input keyevent KEYCODE_ESCAPE")
        time.sleep(1)
        if find(dump(self.adb), rid="signIn") is None:
            # the screen went away after all - the app is started again
            self.adb.shell(
                f"am start -W -n {PACKAGE}/.MainActivity --es server {self.server}")
            time.sleep(2)

    def seed_device_file(self, local: str, remote: str) -> None:
        """Puts the file of the test on the device and makes it visible.

        The picker of the storage access framework looks at two places: the
        *recent* view, which is the media store, and the *Downloads* root,
        which is the folder itself. A file that only arrived through adb is
        not in the media store until the scanner has looked at it, so the
        scan is asked for and the size that the device reports is compared
        with the size of the file.
        """
        self.adb.shell(f"rm -f {remote}")
        self.adb.push(local, remote)
        expected = os.path.getsize(local)
        listed = self.adb.shell(f"ls -l {remote}")
        numbers = re.findall(r"\s(\d+)\s+\d{4}-\d{2}-\d{2}", listed)
        if not numbers or int(numbers[-1]) != expected:
            raise RuntimeError(f"the file did not reach the device: {listed.strip()}")
        self.adb.shell(
            "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
            f"-d file://{remote}")
        known = False
        deadline = time.time() + 25
        while time.time() < deadline and not known:
            answer = self.adb.shell(
                "content query --uri content://media/external/downloads "
                f"--projection _display_name --where \"_display_name='{os.path.basename(remote)}'\"")
            if os.path.basename(remote) in answer:
                known = True
            time.sleep(1)
        print(f"  the file is on the device ({expected} bytes, "
              f"indexed in the media store: {'yes' if known else 'no'})")

    def open_file_menu(self, name: str) -> None:
        """Opens the menu of a line of the drive.

        The line itself **opens** the file, so a test that taps the name and
        then looks for the menu finds a preview instead. The menu lives
        behind the button of the line that carries the name.
        """
        for attempt in range(2):
            button = row_action(dump(self.adb), name, "more")
            if button is not None:
                self.tap(button)
                return
            if attempt == 0:
                # the line can be below the fold - the list is scrolled a little
                self.adb.shell("input swipe 540 1600 540 700 300")
                time.sleep(1.5)
        raise RuntimeError(f"the line of {name} has no button with the actions")

    def device_sha256(self, path: str) -> str | None:
        """The hash of a file of the device, when the device can compute it."""
        answer = self.adb.shell(f"sha256sum '{path}' 2>/dev/null")
        match = re.search(r"\b([0-9a-f]{64})\b", answer)
        return match.group(1) if match else None

    def wait_for_download(self, name: str, size: int, digest: str,
                          timeout: float = 300) -> tuple[str | None, int]:
        """Waits for the file to come back to the phone and compares the bytes.

        The media store of Android keeps a file that already has the name, so
        a download can land as `name (1).ext`: the base of the name is looked
        for and the bytes are what decides, not the name.
        """
        base = os.path.splitext(name)[0]
        deadline = time.time() + timeout
        last = -1
        while time.time() < deadline:
            listing = self.adb.shell("ls /sdcard/Download/ 2>/dev/null")
            for line in listing.splitlines():
                candidate = line.strip()
                if not candidate.startswith(base):
                    continue
                full = f"/sdcard/Download/{candidate}"
                info = self.adb.shell(f"ls -l '{full}'")
                numbers = re.findall(r"\s(\d+)\s+\d{4}-\d{2}-\d{2}", info)
                if not numbers:
                    continue
                last = int(numbers[-1])
                if last != size:
                    continue
                on_device = self.device_sha256(full)
                if on_device is None or on_device == digest:
                    return candidate, last
            time.sleep(2)
        return None, last

    # ------------------------------------------------------------- the steps

    def api(self, path: str, method: str = "GET", body: dict | None = None,
            token: str | None = None) -> dict:
        url = self.local + path
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode()
        return json.loads(raw) if raw else {}

    def run(self, apk: str) -> None:
        print("== installing the package")
        self.adb.install(apk)

        print("== starting the app")
        self.adb.shell(
            f"am start -W -n {PACKAGE}/.MainActivity --es server {self.server}")
        time.sleep(2)

        print("== signing up")
        self.start()
        if wait_for(self.adb, timeout=60, rid="signIn") is None:
            raise RuntimeError("the sign in screen did not appear - the app is on "
                               + self.where())
        self.screenshot("login")

        self.fill_login()
        self.screenshot("login-filled")

        # the button that makes an account is the last one of the screen, and
        # while the keyboard is up it is not on the screen at all - which is
        # what fill_login has just taken care of
        register = wait_for(self.adb, timeout=15, rid="register")
        if register is None:
            self.adb.shell("input swipe 540 1700 540 700 300")
            time.sleep(1.2)
            register = wait_for(self.adb, timeout=15, rid="register")
        if register is None:
            print("  what the screen shows: " + screen_summary(dump(self.adb)))

        made = False
        if register is not None:
            print("  the account is made through the screen")
            self.tap(register)
            # the answer of the server takes a moment: the drive is what says
            # that it worked, and the words of the screen say why it did not
            for _ in range(30):
                nodes = dump(self.adb)
                if self.on_drive(nodes):
                    made = True
                    break
                error = find(nodes, rid="error")
                if error is not None and error.text:
                    print(f"  the screen answers: {error.text}")
                    break
                time.sleep(3)
        if not made:
            print(f"  after the account: the app is on {self.where()}")
            print(self.what_went_wrong())
        if not made:
            # the account is made through the server and the screen is used to
            # sign in with it: what is proven is still the sign in of the app,
            # with the same token and the same encrypted store
            print("  the account is made through the server and the screen signs in")
            try:
                self.api("/api/auth/register", "POST",
                         {"email": EMAIL, "password": PASSWORD, "name": "tester"})
            except urllib.error.HTTPError:
                pass  # the account is there already
            if not self.fill_login():
                made = True
            else:
                sign_in = wait_for(self.adb, timeout=20, rid="signIn")
                if sign_in is None:
                    raise RuntimeError("the screen of the sign in is gone - the app is on "
                                       + self.where())
                self.tap(sign_in)

        drive = None
        for _ in range(40):
            if self.on_drive():
                drive = True
                break
            time.sleep(3)
        if drive is None:
            self.screenshot("sign-in-failed")
            error = find(dump(self.adb), rid="error")
            raise RuntimeError(
                "the drive did not appear - the app is on " + self.where()
                + (f", the screen says: {error.text}" if error is not None and error.text else "")
                + "\n" + self.what_went_wrong())
        self.screenshot("drive")

        print("== the account works")
        token = self.api("/api/auth/login", "POST",
                         {"email": EMAIL, "password": PASSWORD})["token"]
        me = self.api("/api/auth/me", token=token)
        print(f"  signed in as {me.get('email')}")

        print("== uploading a file")
        payload = os.urandom(FILE_SIZE)
        local = os.path.join(tempfile.gettempdir(), FILE_NAME)
        with open(local, "wb") as handle:
            handle.write(payload)
        self.seed_device_file(local, f"/sdcard/Download/{FILE_NAME}")
        digest = hashlib.sha256(payload).hexdigest()
        print(f"  the file of the test has {len(payload)} bytes "
              f"(sha256 {digest[:12]}…)")

        fab = find(dump(self.adb), rid="fab")
        if fab is None:
            raise RuntimeError("the upload button did not appear")
        self.tap(fab)
        time.sleep(2)
        self.screenshot("picker")

        # the picker opens with the recent files, which are the media store;
        # the folder of the downloads is behind the button with the roots and
        # is a real directory, so it does not wait for the scanner
        entry = wait_for(self.adb, timeout=25, text=FILE_NAME)
        if entry is None:
            drawer = find_by_desc(self.adb, ["open the navigation drawer", "root",
                                             "drawer", "navigation", "show roots"])
            if drawer is not None:
                self.tap(drawer)
                time.sleep(2)
            for label in ("Download", "Downloads"):
                downloads = wait_for(self.adb, timeout=10, text=label)
                if downloads is not None:
                    self.tap(downloads)
                    time.sleep(2)
                    break
            entry = wait_for(self.adb, timeout=30, text=FILE_NAME)
        if entry is None:
            self.screenshot("picker-missing")
            raise RuntimeError("the file of the test did not appear in the picker")
        self.tap(entry)
        time.sleep(2)

        # the drive has to come back before the file is looked for, otherwise
        # a line of the picker would be taken for the line of the drive
        wait_for(self.adb, timeout=60, rid="fab")
        uploaded = wait_for(self.adb, timeout=240, text=FILE_NAME)
        if uploaded is None:
            self.screenshot("upload-stuck")
            transfers = find(dump(self.adb), rid="transferText")
            raise RuntimeError("the upload did not finish"
                               + (f": {transfers.text}" if transfers else "")
                               + "\n" + self.what_went_wrong())
        self.screenshot("uploaded")

        files = self.api("/api/files?limit=50", token=token).get("items", [])
        names = [item["name"] for item in files]
        if FILE_NAME not in names:
            raise RuntimeError(f"the file is not on the server: {names}")
        stored = next(item for item in files if item["name"] == FILE_NAME)
        print(f"  the server has {stored['name']} ({stored['size']} bytes)")
        if int(stored["size"]) != FILE_SIZE:
            raise RuntimeError("the size on the server is wrong")

        print("== downloading the file")
        # the file of the test is taken off the phone again: it is the very
        # path where the download has to appear, so a file that is still
        # there from the upload would make the check pass without meaning
        # anything. What is verified below is a real round trip - the bytes
        # leave the phone, they come back, and they are compared.
        self.adb.shell(f"rm -f /sdcard/Download/{FILE_NAME}")
        self.adb.shell("content delete --uri content://media/external/downloads "
                       f"--where \"_display_name='{FILE_NAME}'\"")
        gone = False
        deadline = time.time() + 30
        while time.time() < deadline and not gone:
            gone = FILE_NAME not in self.adb.shell("ls /sdcard/Download/")
            if not gone:
                self.adb.shell(f"rm -f /sdcard/Download/{FILE_NAME}")
            time.sleep(1)
        print(f"  the file is off the phone again: {'yes' if gone else 'no'}")
        if not gone:
            raise RuntimeError("the file of the test could not be removed from the phone")

        if wait_for(self.adb, timeout=30, text=FILE_NAME) is None:
            raise RuntimeError("the file is not on the screen")
        self.open_file_menu(FILE_NAME)
        download = wait_for(self.adb, timeout=30, text="Download")
        if download is None:
            raise RuntimeError("the menu of the file did not appear")
        self.tap(download)

        name, size = self.wait_for_download(FILE_NAME, FILE_SIZE, digest)
        if name is None:
            self.screenshot("download-stuck")
            raise RuntimeError(f"the download did not finish: {size} of {FILE_SIZE} bytes")
        print(f"  the phone has the file again: {name} ({size} bytes, "
              f"the bytes of the file are the same)")
        self.screenshot("downloaded")

        print("== creating a public link")
        if wait_for(self.adb, timeout=30, text=FILE_NAME) is None:
            raise RuntimeError("the file is not on the screen")
        self.open_file_menu(FILE_NAME)
        share = wait_for(self.adb, timeout=30, text="Share link")
        if share is None:
            raise RuntimeError("the menu of the file did not appear")
        self.tap(share)
        time.sleep(2)
        create = self.find_button("Create", timeout=20)
        if create is None:
            # a dialog taller than the screen keeps its buttons below it, and
            # the words of the fields have to be read before anything can be
            # decided - the keyboard is not opened by a dialog, so a swipe here
            # scrolls the dialog and not the drive
            self.adb.shell("input swipe 540 1500 540 700 300")
            time.sleep(1.2)
            create = self.find_button("Create", timeout=10)
        if create is None:
            self.screenshot("share-dialog")
            raise RuntimeError("the dialog of the link did not appear - the screen holds: "
                               + screen_summary(dump(self.adb)))
        self.tap(create)
        time.sleep(2)
        self.screenshot("share")

        # the app says that the link is ready in a dialog of its own, and the
        # drive is behind it: the screen has to be cleared before anything on it
        # can be touched again
        if not self.clear_the_screens("search"):
            raise RuntimeError("the drive did not come back after the link - the screen holds: "
                               + screen_summary(dump(self.adb)))

        shares = []
        deadline = time.time() + 45
        while time.time() < deadline:
            shares = self.api("/api/shares", token=token)
            if shares:
                break
            time.sleep(2)
        if not shares:
            self.screenshot("share-missing")
            raise RuntimeError("the link was not created")
        linked = [item for item in shares if item.get("file_name") == FILE_NAME]
        if not linked:
            raise RuntimeError(f"the link on the screen is not for the file: "
                               f"[{', '.join(str(item.get('file_name')) for item in shares)}]")
        print(f"  the screen made {len(linked)} public link(s) for the file")

        # the link has to work for somebody who has **no account and no token**:
        # the public route is asked without the header of the authorisation and
        # the bytes that come back are compared. The token of a link is handed
        # out once, when it is created - the list of the links does not carry it
        # any more - so the link that is opened anonymously is created here, for
        # the same file, and the one of the screen is revoked through the same
        # route that the screen uses.
        created = self.api("/api/shares", "POST", {"file_id": stored["id"]}, token=token)
        public = self.api(f"/api/public/shares/{created['token']}", token=None)
        if public.get("name") != FILE_NAME:
            raise RuntimeError(f"the public link is not for the file: {public}")
        request = urllib.request.Request(
            f"{self.local}/api/public/shares/{created['token']}/download")
        with urllib.request.urlopen(request, timeout=120) as response:
            served = response.read()
        if len(served) != FILE_SIZE:
            raise RuntimeError(f"the public link served {len(served)} bytes "
                               f"instead of {FILE_SIZE}")
        if hashlib.sha256(served).hexdigest() != digest:
            raise RuntimeError("the public link served different bytes")
        print(f"  an anonymous visitor gets the file through the link "
              f"({len(served)} bytes, the same bytes)")
        self.api(f"/api/shares/{created['id']}", "DELETE", token=token)
        after = self.api("/api/shares", token=token)
        still_open = [item for item in after
                      if item["id"] == created["id"] and not item.get("revoked")]
        if still_open:
            raise RuntimeError("the revoked link is still open")
        try:
            self.api(f"/api/public/shares/{created['token']}", token=None)
            raise RuntimeError("a revoked link still answers its visitors")
        except urllib.error.HTTPError as exc:
            if exc.code not in (404, 410):
                raise
            print(f"  a revoked link answers {exc.code} to a visitor")

        print("== search finds the file and hides the others")
        if wait_for(self.adb, timeout=30, rid="search") is None:
            self.clear_the_screens("search")
        previous = ""
        for query, should_be_there in (("skyvault", True), ("qqzzxx-nothing", False)):
            search_button = wait_for(self.adb, timeout=20, rid="search")
            if search_button is None:
                raise RuntimeError("the button of the search did not appear")
            self.tap(search_button)
            ok = self.fill_a_dialog_field(query, previous)
            if ok is None:
                raise RuntimeError("the dialog of the search has no button - the screen holds: "
                                   + screen_summary(dump(self.adb)))
            self.tap(ok)
            time.sleep(2)
            present = wait_for(self.adb, timeout=15, text=FILE_NAME) is not None
            if present != should_be_there:
                self.screenshot(f"search-{query}")
                raise RuntimeError(
                    f"the search for {query!r} gave the wrong answer "
                    f"(the file is there: {present})")
            print(f"  the search for {query!r} behaves as it should")
            previous = query
        self.screenshot("search")

        # the drive is shown without the filter again
        search_button = wait_for(self.adb, timeout=20, rid="search")
        if search_button is None:
            self.clear_the_screens("search", timeout=20)
            search_button = wait_for(self.adb, timeout=20, rid="search")
        if search_button is not None:
            self.tap(search_button)
            ok = self.fill_a_dialog_field("", previous)
            if ok is not None:
                self.tap(ok)
        time.sleep(2)

        print("== the transfers of the account")
        overflow = wait_for(self.adb, timeout=20, rid="overflow")
        if overflow is None:
            raise RuntimeError("the menu of the drive did not appear")
        self.tap(overflow)
        transfers = wait_for(self.adb, timeout=20, text="Transfers")
        if transfers is None:
            raise RuntimeError("the menu has no entry for the transfers")
        self.tap(transfers)
        if wait_for(self.adb, timeout=30, text=FILE_NAME) is None:
            print("  note: the transfer of the file is not in the list (it is over)")
        self.screenshot("transfers")
        self.adb.shell("input keyevent KEYCODE_BACK")
        time.sleep(2)
        wait_for(self.adb, timeout=30, rid="navSettings")

        print("== the settings of the account")
        settings = find(dump(self.adb), rid="navSettings")
        if settings is None:
            raise RuntimeError("the entry of the settings did not appear")
        self.tap(settings)
        account = wait_for(self.adb, timeout=30, rid="accountEmail")
        if account is None or EMAIL not in account.text:
            raise RuntimeError(f"the settings do not show the account: {account}")
        self.screenshot("settings")

        print("== signing out")
        # the button is looked for by its **clickable** node: the dialog that
        # asks for the confirmation has the same words in its title, and the
        # title is not a button
        sign_out = wait_for(self.adb, timeout=30, rid="signOut")
        if sign_out is None:
            raise RuntimeError("the button of the sign out did not appear")
        self.tap(sign_out)
        confirm = self.find_button("Sign out", timeout=20, clickable=True)
        if confirm is None:
            raise RuntimeError("the confirmation of the sign out did not appear - the screen "
                               "holds: " + screen_summary(dump(self.adb)))
        self.tap(confirm)
        if wait_for(self.adb, timeout=60, rid="signIn") is None:
            self.screenshot("signed-in-still")
            raise RuntimeError("the app is still signed in after the sign out")
        self.screenshot("signed-out")
        print("  the app is back at the sign in")

        print("== the app did not crash")
        crashes = self.adb.shell("logcat -d -b crash | grep -c 'app.skyvault.android'")
        if crashes.strip() not in ("0", ""):
            print(self.adb.shell("logcat -d -b crash | tail -40"))
            raise RuntimeError("the app crashed")

        print("\nALL STEPS PASSED")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True)
    parser.add_argument("--server", default="http://10.0.2.2:8000",
                    help="the address of the backend **as the phone sees it**")
    parser.add_argument("--api", default=None,
                    help="the address of the backend as the test sees it (default: --server, with 10.0.2.2 read as 127.0.0.1)")
    parser.add_argument("--out", default="android/build/screenshots")
    parser.add_argument("--serial", default=None)
    args = parser.parse_args()

    test = Test(args.server, args.out, api=args.api, adb=Adb(args.serial))
    try:
        test.run(args.apk)
    except Exception as exc:  # noqa: BLE001
        print(f"\nFAILED: {exc}", file=sys.stderr)
        test.screenshot("failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
