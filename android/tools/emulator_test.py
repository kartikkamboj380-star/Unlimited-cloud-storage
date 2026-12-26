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
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

PACKAGE = "app.skyvault.android"
EMAIL = "tester@example.com"
PASSWORD = "secret1234"
FILE_NAME = "skyvault-test.bin"
FILE_SIZE = 3 * 1024 * 1024 + 1234


# --------------------------------------------------------------- the shell

class Adb:
    def __init__(self, serial: str | None = None):
        self.serial = serial
        self.adb = os.environ.get("ADB", "adb")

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


# ------------------------------------------------------------ the elements

class Node:
    def __init__(self, element: ET.Element):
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


def walk(element: ET.Element, out: list[Node]) -> None:
    node = Node(element)
    out.append(node)
    for child in element:
        walk(child, out)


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
         desc: str | None = None, contains: bool = False) -> Node | None:
    for node in nodes:
        if rid is not None and not node.rid.endswith(":id/" + rid):
            continue
        if desc is not None and node.desc != desc:
            continue
        if text is not None:
            if contains:
                if text not in node.text:
                    continue
            elif node.text != text:
                continue
        return node
    return None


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
    def __init__(self, adb: Adb, server: str, out: str):
        self.adb = adb
        self.server = server.rstrip("/")
        self.out = out
        os.makedirs(out, exist_ok=True)
        self.step = 0

    def screenshot(self, name: str) -> str:
        self.step += 1
        path = os.path.join(self.out, f"{self.step:02d}-{name}.png")
        data = self.adb.run_binary("exec-out", "screencap", "-p", timeout=120)
        with open(path, "wb") as handle:
            handle.write(data)
        print(f"  screenshot: {path}")
        return path

    def tap(self, node: Node) -> None:
        x, y = node.center
        print(f"  tap {node.text or node.rid or node.desc} at {x},{y}")
        self.adb.shell(f"input tap {x} {y}")
        time.sleep(1.2)

    def type_text(self, node: Node, text: str) -> None:
        self.tap(node)
        self.adb.shell(f"input text '{text}'")
        time.sleep(0.6)

    # ------------------------------------------------------------- the steps

    def api(self, path: str, method: str = "GET", body: dict | None = None,
            token: str | None = None) -> dict:
        url = self.server + path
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
        sign_in = wait_for(self.adb, timeout=60, rid="signIn")
        if sign_in is None:
            raise RuntimeError("the sign in screen did not appear")
        self.screenshot("login")

        email = wait_for(self.adb, timeout=30, rid="email")
        password = wait_for(self.adb, timeout=30, rid="password")
        if email is None or password is None:
            raise RuntimeError("the fields of the sign in did not appear")
        self.type_text(email, EMAIL)
        self.type_text(password, PASSWORD)
        register = find(dump(self.adb), rid="register")
        if register is not None:
            self.tap(register)
        else:
            self.tap(find(dump(self.adb), rid="signIn"))

        drive = wait_for(self.adb, timeout=60, rid="list")
        if drive is None:
            raise RuntimeError("the drive did not appear - the sign in failed")
        self.screenshot("drive")

        print("== the account works")
        token = self.api("/api/auth/login", "POST",
                         {"email": EMAIL, "password": PASSWORD})["token"]
        me = self.api("/api/auth/me", token=token)
        print(f"  signed in as {me.get('email')}")

        print("== uploading a file")
        payload = os.urandom(FILE_SIZE)
        local = os.path.join(self.out, FILE_NAME)
        with open(local, "wb") as handle:
            handle.write(payload)
        self.adb.shell(f"push {local} /sdcard/Download/{FILE_NAME}")
        time.sleep(1)

        fab = find(dump(self.adb), rid="fab")
        if fab is None:
            raise RuntimeError("the upload button did not appear")
        self.tap(fab)
        time.sleep(2)
        self.screenshot("picker")

        entry = wait_for(self.adb, timeout=25, text=FILE_NAME)
        if entry is None:
            # the picker opens with the recent files - the folder of the
            # downloads is behind the button with the roots
            drawer = find_by_desc(self.adb, ["root", "drawer", "navigation"])
            if drawer is not None:
                self.tap(drawer)
                time.sleep(1.5)
            downloads = wait_for(self.adb, timeout=20, text="Downloads")
            if downloads is not None:
                self.tap(downloads)
                time.sleep(2)
            entry = wait_for(self.adb, timeout=25, text=FILE_NAME)
        if entry is None:
            raise RuntimeError("the file of the test did not appear in the picker")
        self.tap(entry)
        time.sleep(2)

        uploaded = wait_for(self.adb, timeout=180, text=FILE_NAME)
        if uploaded is None:
            raise RuntimeError("the upload did not finish")
        self.screenshot("uploaded")

        files = self.api("/api/files?limit=50", token=token).get("items", [])
        names = [item["name"] for item in files]
        if FILE_NAME not in names:
            raise RuntimeError(f"the file is not on the server: {names}")
        stored = [item for item in files if item["name"] == FILE_NAME][0]
        print(f"  the server has {stored['name']} ({stored['size']} bytes)")
        if int(stored["size"]) != FILE_SIZE:
            raise RuntimeError("the size on the server is wrong")

        print("== downloading the file")
        row = wait_for(self.adb, timeout=30, text=FILE_NAME)
        if row is None:
            raise RuntimeError("the file is not on the screen")
        self.tap(row)
        download = wait_for(self.adb, timeout=30, text="Download")
        if download is None:
            raise RuntimeError("the menu of the file did not appear")
        self.tap(download)

        deadline = time.time() + 180
        size = -1
        while time.time() < deadline:
            listing = self.adb.shell(f"ls -l /sdcard/Download/{FILE_NAME}")
            numbers = re.findall(r"\s(\d+)\s+\d{4}-\d{2}-\d{2}", listing)
            if numbers:
                size = int(numbers[-1])
                if size == FILE_SIZE:
                    break
            time.sleep(2)
        if size != FILE_SIZE:
            raise RuntimeError(f"the download did not finish: {size} of {FILE_SIZE} bytes")
        print(f"  the phone has the file ({size} bytes)")
        self.screenshot("downloaded")

        print("== creating a public link")
        row = wait_for(self.adb, timeout=30, text=FILE_NAME)
        self.tap(row)
        share = wait_for(self.adb, timeout=30, text="Share link")
        if share is None:
            raise RuntimeError("the menu of the file did not appear")
        self.tap(share)
        time.sleep(1.5)
        create = wait_for(self.adb, timeout=30, text="Create")
        if create is None:
            raise RuntimeError("the dialog of the link did not appear")
        self.tap(create)
        time.sleep(2)
        self.screenshot("share")

        shares = self.api("/api/shares", token=token)
        if not shares:
            raise RuntimeError("the link was not created")
        print(f"  the account has {len(shares)} public link(s)")

        print("== the settings of the account")
        settings = find(dump(self.adb), rid="navSettings")
        if settings is not None:
            self.tap(settings)
            time.sleep(2)
            self.screenshot("settings")

        print("== the app did not crash")
        crashes = self.adb.shell("logcat -d -b crash | grep -c 'app.skyvault.android'")
        if crashes.strip() not in ("0", ""):
            print(self.adb.shell("logcat -d -b crash | tail -40"))
            raise RuntimeError("the app crashed")

        print("\nALL STEPS PASSED")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True)
    parser.add_argument("--server", default="http://10.0.2.2:8000")
    parser.add_argument("--out", default="android/build/screenshots")
    parser.add_argument("--serial", default=None)
    args = parser.parse_args()

    test = Test(Adb(args.serial), args.server, args.out)
    try:
        test.run(args.apk)
    except Exception as exc:  # noqa: BLE001
        print(f"\nFAILED: {exc}", file=sys.stderr)
        test.screenshot("failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
