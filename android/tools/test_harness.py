#!/usr/bin/env python3
"""Tests the finder of the emulator harness without an emulator.

The harness looks for the elements of the app in the dump of the view
hierarchy of Android, which is an XML tree with the bounds of every element
in pixels. That logic is the part of the test that can be wrong without any
fault of the app, so it is tested here on a hierarchy that is **modelled on
the layouts of the app** - the same ids, the same shape of the lines:

  * the button with the actions of a line is found for the right line, and
    not for the neighbour of that line,
  * a name that is not on the screen has no button,
  * the bounds of an element that has no size are not used,
  * `adb` is found where the SDK of the machine keeps it.

Usage: python3 android/tools/test_harness.py
"""
from __future__ import annotations

import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import emulator_test as harness  # noqa: E402

failures = 0


def check(what: str, ok: bool) -> None:
    global failures
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        failures += 1


def node(resource="", text="", bounds="", clazz="android.widget.TextView",
         clickable="false", desc=""):
    element = ET.Element("node", {
        "resource-id": resource,
        "text": text,
        "bounds": bounds,
        "class": clazz,
        "clickable": clickable,
        "content-desc": desc,
    })
    return element


def line(name: str, top: int, height: int = 160) -> ET.Element:
    """One line of the drive: the text of the file and the button of it.

    The button is a **sibling** of the text, both of them inside the line -
    exactly the shape of item_file.xml, where the name and the meta line are
    in one box and the button with the three points stands beside it.
    """
    bottom = top + height
    row = node(clazz="android.widget.LinearLayout", bounds=f"[0,{top}][1080,{bottom}]")
    texts = node(clazz="android.widget.LinearLayout", bounds=f"[150,{top + 10}][900,{bottom - 10}]")
    texts.append(node("app.skyvault.android:id/name", name, f"[150,{top + 14}][900,{top + 74}]"))
    texts.append(node("app.skyvault.android:id/meta", "3.0 MB",
                      f"[150,{top + 78}][900,{top + 130}]"))
    row.append(texts)
    row.append(node("app.skyvault.android:id/more", "", f"[940,{top + 44}][1040,{top + 116}]",
                    clazz="android.widget.ImageView", clickable="true"))
    return row


def dump_of(root: ET.Element) -> list[harness.Node]:
    nodes: list[harness.Node] = []
    harness.walk(root, nodes)
    return nodes


def here_of(path):
    return os.path.dirname(os.path.abspath(path))


def screen(*children):
    """One screen: the nodes given, as a device would report them."""
    root = node(clazz="android.widget.FrameLayout")
    for child in children:
        root.append(child)
    return dump_of(root)


def test_row_action() -> None:
    print("== the button of a line")
    screen = node(clazz="android.widget.FrameLayout", bounds="[0,0][1080,2340]")
    list_view = node("app.skyvault.android:id/list", bounds="[0,300][1080,2100]",
                     clazz="android.widget.ListView")
    list_view.append(line("skyvault-test.bin", 300))
    list_view.append(line("another-file.bin", 460))
    list_view.append(line("skyvault-test.bin", 1200))  # a second file with the same name
    screen.append(list_view)
    nodes = dump_of(screen)

    button = harness.row_action(nodes, "skyvault-test.bin", "more")
    check("the button of the line is found", button is not None)
    check("the button is the clickable one", button is not None and button.clickable)
    check("the button belongs to the line that was looked for",
          button is not None and button.bounds == "[940,344][1040,416]")

    other = harness.row_action(nodes, "another-file.bin", "more")
    check("a different line gives a different button",
          other is not None and other.bounds == "[940,504][1040,576]")

    check("a line that is not there has no button",
          harness.row_action(nodes, "missing.bin", "more") is None)
    check("an action that does not exist is not found",
          harness.row_action(nodes, "skyvault-test.bin", "nope") is None)


def test_find() -> None:
    print("== the elements of a dialog")
    dialog = node(clazz="android.widget.FrameLayout", bounds="[0,0][1080,2340]")
    dialog.append(node("", "Sign out", "[60,900][1020,980]"))            # the title
    dialog.append(node("", "Sign out", "[700,1200][980,1300]",           # the button
                       clazz="android.widget.Button", clickable="true"))
    dialog.append(node("", "Cancel", "[420,1200][690,1300]",
                       clazz="android.widget.Button", clickable="true"))
    nodes = dump_of(dialog)

    plain = harness.find(nodes, text="Sign out")
    wanted = harness.find(nodes, text="Sign out", clickable=True)
    check("the first element with the words is the title", plain is not None and not plain.clickable)
    check("the clickable element with the words is the button",
          wanted is not None and wanted.clickable and wanted.clazz.endswith("Button"))
    check("an element without a size is not used",
          harness.rect(harness.Node(ET.Element("node", {"bounds": "[0,0][0,0]"}))) is None)
    check("an element with a size is used",
          harness.rect(harness.Node(ET.Element("node", {"bounds": "[10,20][30,40]"}))) == (10, 20, 30, 40))


def test_push_command() -> None:
    print("== the file reaches the device with the right command")
    source = harness.Adb.__dict__.get("push")
    check("the harness has a method that pushes a file", source is not None)
    with open(os.path.join(HERE, "emulator_test.py"), encoding="utf-8") as handle:
        text = handle.read()
    check("the harness does not use `adb shell push`",
          'shell(f"push ' not in text and "shell(\"push " not in text)
    check("the harness does not look for adb in the path only",
          "resolve_adb" in text and "platform-tools" in text)


def test_adb_resolution() -> None:
    print("== adb is found")
    saved = dict(os.environ)
    root = f"/tmp/fake-sdk-{os.getpid()}"
    binary = os.path.join(root, "platform-tools", "adb")
    os.makedirs(os.path.dirname(binary), exist_ok=True)
    with open(binary, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\n")
    os.chmod(binary, 0o755)
    try:
        # nowhere: the harness has to say so instead of raising FileNotFoundError.
        # the list of places is given empty on purpose - a runner **has** an SDK,
        # and a test that depends on the machine it runs on is not a test
        os.environ.pop("ADB", None)
        os.environ["PATH"] = "/nonexistent"
        for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_SDK", "SDKROOT"):
            os.environ.pop(name, None)
        try:
            harness.resolve_adb(candidates=[])
            reported = False
        except RuntimeError as exc:
            reported = "adb was not found" in str(exc)
        check("a machine without adb is reported with a sentence", reported)

        # in the SDK of the environment, where the image of a runner keeps it
        os.environ["ANDROID_HOME"] = root
        check("the SDK of the environment is looked in",
              binary in harness.adb_candidates())
        check("adb of the SDK is found", harness.resolve_adb() == binary)

        # pointed at by the environment, which wins over everything
        os.environ["ADB"] = binary
        check("ADB of the environment is used", harness.resolve_adb() == binary)
        os.environ.pop("ADB", None)

        # and a broken ADB does not hide the SDK
        os.environ["ADB"] = "/nonexistent/adb"
        check("an ADB that is not there is not used", harness.resolve_adb() == binary)
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_typing() -> None:
    """The sign in has to survive a screen that moves.

    The first run of the app on the emulator failed here: the keyboard opened
    after the first touch, everything below it moved up, and the words were
    typed into the place where a field had been. So the harness may not hand a
    node it found *before* the touch to the code that types.
    """
    print("== typing into a screen that moves")
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "emulator_test.py"), encoding="utf-8") as handle:
        text = handle.read()
    check("the field is looked up by its name again before every touch",
          'self.type_text("email"' in text and 'self.type_text("password"' in text)
    check("no node found earlier is typed into",
          "self.type_text(email" not in text and "self.type_text(password" not in text)
    check("what was typed is read back", "nothing was typed into" in text)
    check("the field is emptied before it is filled", '"67"' in text)
    check("the keyboard is closed before the screen is trusted",
          "KEYCODE_BACK" in text and "KEYCODE_ESCAPE" in text)
    check("a screen of the emulator is checked before it is kept",
          "looks_like_a_screen" in text)
    check("the button of a dialog is looked for after the keyboard is closed",
          text.count("KEYCODE_BACK") >= 2)
    check("the screen is explained when an element is missing",
          "screen_summary" in text)


def test_two_addresses() -> None:
    """The phone and the test do not see the backend at the same address.

    `10.0.2.2` is the emulator's name for the computer it runs on. The test
    process runs **on** that computer, where the address is `127.0.0.1` - and
    asking `10.0.2.2` from there waits for nothing: "urlopen error timed out".
    """
    print("== two addresses for one backend")
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "emulator_test.py"), encoding="utf-8") as handle:
        text = handle.read()
    test = harness.Test("http://10.0.2.2:8000", "/tmp/harness-addresses")
    check("the app is sent to the address of the emulator",
          test.server == "http://10.0.2.2:8000")
    check("the test asks the backend of the computer it runs on",
          test.local == "http://127.0.0.1:8000")
    check("the address of the test can be given",
          harness.Test("http://10.0.2.2:8000", "/tmp/harness-addresses",
               api="http://127.0.0.1:9999").local == "http://127.0.0.1:9999")
    check("what the test itself sends goes to the computer, not to the emulator",
          "url = self.local + path" in text)
    check("a download opened by the test uses the same address",
          "{self.local}/api/public/shares/" in text)


def test_the_driver_calls_only_what_it_defines() -> None:
    """A helper that is used and does not exist is a hole in the ground.

    An edit meant to put a method *before* another one replaced the definition
    of it instead: the driver went on calling `where()`, python compiled the file
    without a word - the body of the method was simply no longer attached to a
    name - and the hole would have opened at the moment a screen was misread,
    which is exactly the moment the driver is needed most.
    """
    print("== the driver calls what it defines")
    with open(os.path.join(here_of(__file__), "emulator_test.py"), encoding="utf-8") as handle:
        text = handle.read()
    methods = set(re.findall(r"^    def (\w+)", text, re.M))
    functions = set(re.findall(r"^def (\w+)", text, re.M))
    attributes = set(re.findall(r"self\.(\w+)\s*=", text))
    used = set(re.findall(r"self\.(\w+)\(", text))
    missing = sorted(name for name in used
                     if name not in methods | functions | attributes
                     and not name.startswith("__"))
    check("every self.<name>( is a method, a function or an attribute", not missing)
    if missing:
        print("     not defined: " + ", ".join(missing))
    for name in ("where", "on_drive", "clear_the_screens", "find_button",
                 "fill_a_dialog_field", "fill_login", "what_went_wrong", "start",
                 "type_text", "open_file_menu", "wait_for_download", "screenshot"):
        check(f"the driver defines {name}()", name in methods)
    check("no body is left hanging without a definition",
          "\n\n\n        " not in text)
    check("the words of the failure of the driver are asked for first",
          "awk '/^FAILED:" in open(os.path.join(here_of(__file__), os.pardir, os.pardir,
                                               ".github", "workflows", "android.yml"),
                                  encoding="utf-8").read())


def test_the_empty_drive_is_a_drive() -> None:
    """A folder with nothing in it is still the drive.

    The sign in was proven and the app was looking at the empty drive, and the
    test declared it a failure - because it asked the screen for the list of
    files, and an Android list with no rows has nothing to say about itself.
    """
    print("== the drive with nothing in it")
    empty = screen(node("app.skyvault.android:id/emptyText",
                        "This folder is empty", "[0,900][1080,1000]"),
                   node("app.skyvault.android:id/fab", "", "[880,1900][1040,2060]"))
    full = screen(node("app.skyvault.android:id/list", "", "[0,300][1080,1900]"),
                  node("app.skyvault.android:id/fab", "", "[880,1900][1040,2060]"))
    nav = screen(node("app.skyvault.android:id/accountEmail", "tester@example.com",
                      "[0,2200][500,2280]"))
    login = screen(node("app.skyvault.android:id/signIn", "Sign in",
                        "[40,1500][1040,1640]", clazz="android.widget.Button"))
    check("a drive with files is the drive", harness.shows_the_drive(full))
    check("a drive without files is the drive too", harness.shows_the_drive(empty))
    check("the bar of the navigation is enough", harness.shows_the_drive(nav))
    check("the sign in is not the drive", not harness.shows_the_drive(login))


def test_the_descriptor_outlives_its_block() -> None:
    """A stream that reads through a descriptor needs the descriptor alive.

    The upload of the app ended in "error · 0%" on a real emulator: the file
    was opened, the size was read, the stream was handed over - and the block
    that opened the descriptor closed it on the way out, in the very act of
    returning. Nothing was wrong with the transfer engine (the same engine
    uploads a file against a real backend in the job next to it, green); the
    bytes simply could not be read from a closed file.
    """
    print("== the stream and the descriptor of it")
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, os.pardir, "app", "src", "main", "java", "app",
                           "skyvault", "android", "transfer", "AndroidSegmentSource.java"),
              encoding="utf-8") as handle:
        source = handle.read()
    check("the descriptor of the upload is not opened in a block that closes it",
          "try (android.os.ParcelFileDescriptor" not in source)
    check("a file read from the beginning is left to the stream of the provider",
          "if (offset <= 0) {" in source and "resolver.openInputStream(uri);" in source)
    check("the descriptor is only taken into the hands of the app where it seeks",
          source.index("if (offset <= 0) {") < source.index("openFileDescriptor(uri"))
    check("a class of its own keeps the two together",
          "class DescriptorInputStream" in source)
    check("the descriptor is closed with the stream",
          "closeQuietly(descriptor);" in source.split("class DescriptorInputStream")[1])
    body = source.split("class DescriptorInputStream")[1]
    check("the descriptor of the file is closed once, not twice",
          "closeQuietly(stream);" not in body and "closeQuietly(descriptor);" in body)
    check("a stream that was closed says so instead of reading a dead descriptor",
          "the file is closed" in body and "private boolean closed" in body)
    appending = source.split("streamForAppend(long at) throws IOException")[-1]
    check("a resumed download closes one descriptor, not two",
          "super.close();" not in appending.split("streamForRead")[0]
          and "random.close();" in appending.split("streamForRead")[0])
    check("the bytes of a download are flushed before the file is closed",
          "flush();" in appending.split("streamForRead")[0].split("random.close()")[0])
    check("an offset is jumped to instead of read over",
          "channel.position(offset)" in source and "jump(file, offset)" in source)
    check("a file that cannot be jumped in is still walked to the offset",
          source.count("skipFully(") >= 2)

    with open(os.path.join(here, os.pardir, "app", "src", "main", "java", "app",
                           "skyvault", "android", "ui", "DriveActivity.java"),
              encoding="utf-8") as handle:
        ui = handle.read()
    banner = ui[ui.index("private void showTransfer"):] if "private void showTransfer" in ui \
        else ui[ui.index("transferProgress.setProgress") - 600:]
    check("the reason of a failed transfer is shown on the screen",
          "current.message" in banner[:1200] and '"error".equals(current.status)' in banner[:1200])


def test_a_button_says_itself_in_more_than_one_way() -> None:
    """The word on a button is not always the word to search for.

    The share dialog was on the screen and the test said it was not: it asked
    for the text "Create" exactly, while the theme of the device writes the
    word of a button in capitals.
    """
    print("== the word of a button")
    caps = screen(node("app.skyvault.android:id/button1", "CREATE",
                       "[600,1500][900,1620]", clazz="android.widget.Button",
                       clickable="true"))
    described = screen(node("", "", "[600,1500][900,1620]",
                            clazz="android.widget.Button", clickable="true",
                            desc="Create"))
    invisible = screen(node("app.skyvault.android:id/button1", "Create", ""))
    check("a button in capitals is the button",
          harness.labelled(caps, "Create") is not None)
    check("a button that only describes itself is found",
          harness.labelled(described, "Create") is not None)
    check("a node without bounds on the screen is not a button",
          harness.labelled(invisible, "Create") is None)
    check("another word is not accepted", harness.labelled(caps, "Cancel") is None)
    title = screen(node("", "Sign out", "[80,1200][600,1300]"),
                   node("android:id/button2", "SIGN OUT", "[600,1500][900,1620]",
                        clazz="android.widget.Button", clickable="true"),
                   node("android:id/button1", "Cancel", "[300,1500][600,1620]",
                        clazz="android.widget.Button", clickable="true"))
    check("the title of a dialog is not its button",
          harness.labelled(title, "Sign out", clickable=True).clazz.endswith("Button"))
    check("a word that only a title carries is not a button",
          harness.labelled(title, "Cancel", clickable=True) is not None
          and harness.labelled(screen(node("", "Cancel", "[80,1200][600,1300]")),
                               "Cancel", clickable=True) is None)
    with open(os.path.join(here_of(__file__), "emulator_test.py"), encoding="utf-8") as handle:
        driver = handle.read()
    check("a modal message is closed before the next screen is asked for",
          "def clear_the_screens(" in driver and "self.clear_the_screens(\"search\")" in driver)


def test_api_assumptions() -> None:
    """The mistakes this harness has already made, kept from coming back.

    They all come from the same thing: the server does not answer the way a
    guess would expect.
    """
    print("== the assumptions about the server")
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "emulator_test.py"), encoding="utf-8") as handle:
        text = handle.read()
    # `GET /api/shares` answers with an **empty** token: the raw token of a
    # link is handed out once, by the route that creates it. A test that takes
    # the token from the list opens a link that does not exist.
    check("the anonymous link is taken from the response that creates it",
          'self.api("/api/shares", "POST"' in text)
    check("the token of a link is not read from the list", "shares[-1]" not in text)
    # the drive does not forget a revoked link - the row stays and carries the
    # flag - so the flag is what has to be checked, not the absence
    check("the revoked link is checked by its flag", 'get("revoked")' in text)


def test_http_verbs() -> None:
    """PATCH is not in the list of methods that Java's own connection knows.

    The app renames, moves and stars with PATCH, so the client has to fall back
    to the tunnel that the server understands when the system refuses the
    method - and the server has to accept the tunnel only for the three methods
    it really exposes. `backend/tests/test_method_override.py` holds that half.
    """
    print("== the verbs of the client")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    client = os.path.join(root, "app", "src", "main", "java", "app", "skyvault",
                          "android", "net", "ApiClient.java")
    check("the source of the client is where it is said to be", os.path.isfile(client))
    with open(client, encoding="utf-8") as handle:
        text = handle.read()
    check("the client does not hand PATCH to the connection blind",
          "setMethod(connection, method)" in text)
    check("the client knows the tunnel", "X-HTTP-Method-Override" in text)
    check("the client catches the refusal of the method", "ProtocolException" in text)


def main() -> int:
    test_row_action()
    test_find()
    test_push_command()
    test_adb_resolution()
    test_typing()
    test_two_addresses()
    test_a_button_says_itself_in_more_than_one_way()
    test_the_driver_calls_only_what_it_defines()
    test_the_empty_drive_is_a_drive()
    test_the_descriptor_outlives_its_block()
    test_http_verbs()
    test_api_assumptions()
    print()
    if failures:
        print(f"FAILED: {failures} check(s)")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
