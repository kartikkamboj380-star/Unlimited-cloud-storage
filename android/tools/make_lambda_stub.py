#!/usr/bin/env python3
"""Makes the small jar that the compiler and dexer need for the lambdas.

Android has `java.lang.invoke.LambdaMetafactory` in the runtime, but it is
not part of the public SDK - so `android.jar` does not have it. Without it
the compiler can not translate a lambda and the dexer can not undo the
`invokedynamic` of a lambda.

The class is taken out of the JDK that does the build (it is the very same
class that Android runs) and packed into a jar - it is only used while the
app is built, it never ends up in the package.

Usage:  python3 android/tools/make_lambda_stub.py <output.jar>
"""
from __future__ import annotations

import os
import sys
import zipfile


def find_class(java_home: str) -> bytes | None:
    """The LambdaMetafactory class of the JDK."""
    jmods = os.path.join(java_home, "jmods")
    if not os.path.isdir(jmods):
        return None
    for name in sorted(os.listdir(jmods)):
        if not name.endswith(".jmod"):
            continue
        path = os.path.join(jmods, name)
        try:
            with zipfile.ZipFile(path) as archive:
                for entry in archive.namelist():
                    if entry.endswith("java/lang/invoke/LambdaMetafactory.class"):
                        return archive.read(entry)
        except (zipfile.BadZipFile, OSError):
            continue
    return None


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    out = sys.argv[1]
    java_home = os.environ.get("JAVA_HOME", "")
    if not java_home:
        java_home = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
    data = find_class(java_home)
    if data is None:
        print("LambdaMetafactory was not found in the JDK of " + java_home)
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("java/lang/invoke/LambdaMetafactory.class", data)
    print("wrote " + out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
