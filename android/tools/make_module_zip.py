#!/usr/bin/env python3
"""Packs the compiled package and the dex file into the module of a bundle.

An Android App Bundle holds its modules as zip files with this layout:

    manifest/AndroidManifest.xml   the compiled manifest (proto format)
    resources.pb                   the compiled resources (proto format)
    dex/classes.dex                the code of the module
    res/...                        the files of the resources

`bundletool build-bundle` takes such a module and writes the bundle - the
name of the module comes out of the manifest.

Usage:
  python3 android/tools/make_module_zip.py base.apk classes.dex base.zip
"""
from __future__ import annotations

import os
import sys
import zipfile


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    apk, dex, out = sys.argv[1], sys.argv[2], sys.argv[3]
    if not os.path.isfile(apk):
        print("the package is missing: " + apk)
        return 1
    if not os.path.isfile(dex):
        print("the dex file is missing: " + dex)
        return 1

    with zipfile.ZipFile(apk) as source, zipfile.ZipFile(
            out, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.infolist():
            if entry.filename == "AndroidManifest.xml":
                target.writestr("manifest/AndroidManifest.xml", source.read(entry))
            elif entry.filename == "resources.pb":
                target.writestr("resources.pb", source.read(entry))
            elif entry.filename.startswith("res/"):
                target.writestr(entry.filename, source.read(entry))
        with open(dex, "rb") as handle:
            target.writestr("dex/classes.dex", handle.read())

    print("wrote " + out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
