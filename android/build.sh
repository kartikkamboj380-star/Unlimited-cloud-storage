#!/usr/bin/env bash
#
# Builds the SkyVault app without Gradle.
#
# The app has **no dependency** - it is plain Java on top of the framework
# of Android. That makes the build small and quick: aapt2 compiles the
# resources, javac compiles the sources, d8 turns them into a dex file and
# apksigner signs the package.
#
# The script works with the tools of the Android SDK and a JDK 17. It finds
# them in the usual places, or in the environment:
#
#   ANDROID_SDK_ROOT / ANDROID_HOME   the SDK with the platform and the
#                                    build tools
#   JAVA_HOME                         the JDK 17
#
# Usage:
#   android/build.sh              builds the release package
#   android/build.sh --debug      builds the package with the debug key
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HERE/app/src/main"
BUILD="$HERE/build"

VERSION_NAME="1.1.0"
VERSION_CODE="11"
MIN_SDK=24
TARGET_SDK=34

# ---------------------------------------------------------------- the tools

find_sdk() {
  for candidate in "${ANDROID_SDK_ROOT:-}" "${ANDROID_HOME:-}" "$HOME/android-sdk" "/opt/android-sdk"; do
    if [ -n "$candidate" ] && [ -d "$candidate/platforms" ]; then
      echo "$candidate"
      return 0
    fi
  done
  echo "no Android SDK found - set ANDROID_SDK_ROOT" >&2
  return 1
}

SDK="$(find_sdk)"
# the build tools of the version of the platform - the newest one is only
# used when the wanted version is not there
BUILD_TOOLS="$SDK/build-tools/34.0.0"
if [ ! -x "$BUILD_TOOLS/aapt2" ]; then
  BUILD_TOOLS="$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)"
fi
PLATFORM="$SDK/platforms/android-$TARGET_SDK/android.jar"
[ -f "$PLATFORM" ] || PLATFORM="$(ls -d "$SDK"/platforms/*/android.jar | sort -V | tail -1)"

if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/javac" ]; then
  JAVAC="$JAVA_HOME/bin/javac"
  JAVA="$JAVA_HOME/bin/java"
  KEYTOOL="$JAVA_HOME/bin/keytool"
else
  JAVAC="$(command -v javac)"
  JAVA="$(command -v java)"
  KEYTOOL="$(command -v keytool)"
fi
# the dexer and the signer are shell scripts - they need the java of the JDK
export PATH="$(dirname "$JAVA"):$PATH"
export JAVA_HOME="${JAVA_HOME:-$(dirname "$(dirname "$JAVA")")}"

AAPT2="$BUILD_TOOLS/aapt2"
D8="$BUILD_TOOLS/d8"
ZIPALIGN="$BUILD_TOOLS/zipalign"
APKSIGNER="$BUILD_TOOLS/apksigner"

echo "SDK:        $SDK"
echo "Build tools: $BUILD_TOOLS"
echo "Platform:   $PLATFORM"
echo "Java:       $JAVA"

# ---------------------------------------------------------------- the key

DEBUG=0
BUNDLE=0
for argument in "$@"; do
  case "$argument" in
    --debug) DEBUG=1 ;;
    --bundle) BUNDLE=1 ;;
  esac
done

KEYSTORE="$HERE/release/skyvault-release.jks"
KEY_ALIAS="skyvault"
KEY_PASSWORD="skyvault-release-2024"
STOREPASS="$KEY_PASSWORD"

# A deployment that owns a private key can hand it to the build through the
# environment - the keystore arrives base64 encoded, the password and the
# alias are plain text. When nothing is given, the key of the repository is
# used, so that anybody can build the same signed package.
if [ -n "${SKYVAULT_KEYSTORE_BASE64:-}" ]; then
  KEYSTORE="$HERE/build/release-from-secret.jks"
  KEY_ALIAS="${SKYVAULT_KEY_ALIAS:-skyvault}"
  KEY_PASSWORD="${SKYVAULT_KEY_PASSWORD:-}"
  STOREPASS="$KEY_PASSWORD"
  mkdir -p "$(dirname "$KEYSTORE")"
  printf '%s' "$SKYVAULT_KEYSTORE_BASE64" | base64 -d > "$KEYSTORE"
  echo "==> the keystore of the environment is used"
elif [ -n "${SKYVAULT_KEYSTORE_PATH:-}" ] && [ -f "$SKYVAULT_KEYSTORE_PATH" ]; then
  KEYSTORE="$SKYVAULT_KEYSTORE_PATH"
  KEY_ALIAS="${SKYVAULT_KEY_ALIAS:-skyvault}"
  KEY_PASSWORD="${SKYVAULT_KEY_PASSWORD:-}"
  STOREPASS="$KEY_PASSWORD"
  echo "==> the keystore of the environment is used"
fi

if [ "$DEBUG" = "1" ]; then
  KEYSTORE="$HERE/build/debug.keystore"
  KEY_ALIAS="androiddebugkey"
  STOREPASS="android"
  KEY_PASSWORD="android"
  if [ ! -f "$KEYSTORE" ]; then
    "$KEYTOOL" -genkeypair -keystore "$KEYSTORE" -storepass "$STOREPASS" -keypass "$KEY_PASSWORD" \
      -alias "$KEY_ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
      -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
  fi
else
  if [ ! -f "$KEYSTORE" ]; then
    echo "the release key is missing: $KEYSTORE" >&2
    echo "run android/tools/make_release_key.sh first" >&2
    exit 1
  fi
fi

# --------------------------------------------------------------- the build

rm -rf "$BUILD"
mkdir -p "$BUILD/compiled" "$BUILD/gen" "$BUILD/classes" "$BUILD/dex" "$BUILD/out"

echo "==> compiling the resources"
"$AAPT2" compile --dir "$APP/res" -o "$BUILD/compiled/resources.zip"

echo "==> linking the resources"
"$AAPT2" link \
  -o "$BUILD/out/app-unsigned.apk" \
  -I "$PLATFORM" \
  --manifest "$APP/AndroidManifest.xml" \
  --java "$BUILD/gen" \
  --min-sdk-version "$MIN_SDK" \
  --target-sdk-version "$TARGET_SDK" \
  --version-code "$VERSION_CODE" \
  --version-name "$VERSION_NAME" \
  --auto-add-overlay \
  "$BUILD/compiled/resources.zip"

echo "==> preparing the stub for the lambdas"
python3 "$HERE/tools/make_lambda_stub.py" "$BUILD/stubs.jar" >/dev/null

echo "==> compiling the sources"
find "$APP/java" "$BUILD/gen" -name '*.java' > "$BUILD/sources.txt"
echo "    $(wc -l < "$BUILD/sources.txt") sources, $(find "$APP/java" -name '*.java' | wc -l) of the app"
if ! "$JAVAC" \
  -source 8 -target 8 \
  -bootclasspath "$PLATFORM" \
  -classpath "$PLATFORM:$BUILD/stubs.jar" \
  -encoding UTF-8 \
  -nowarn \
  -d "$BUILD/classes" \
  @"$BUILD/sources.txt"; then
  echo "the compilation failed" >&2
  exit 1
fi

if [ ! -f "$BUILD/classes/app/skyvault/android/MainActivity.class" ]; then
  echo "the compilation did not produce the classes" >&2
  exit 1
fi

echo "==> building the dex file"
find "$BUILD/classes" -name '*.class' > "$BUILD/classes.txt"
"$D8" \
  --lib "$PLATFORM" \
  --lib "$BUILD/stubs.jar" \
  --min-api "$MIN_SDK" \
  --release \
  --output "$BUILD/dex" \
  @"$BUILD/classes.txt"

echo "==> packing the package"
cp "$BUILD/out/app-unsigned.apk" "$BUILD/out/app-unaligned.apk"
(cd "$BUILD/dex" && zip -q -X "$BUILD/out/app-unaligned.apk" classes.dex)
"$ZIPALIGN" -f -p 4 "$BUILD/out/app-unaligned.apk" "$BUILD/out/app-aligned.apk"

echo "==> signing the package"
"$APKSIGNER" sign \
  --ks "$KEYSTORE" \
  --ks-key-alias "$KEY_ALIAS" \
  --ks-pass "pass:$STOREPASS" \
  --key-pass "pass:$KEY_PASSWORD" \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --out "$BUILD/out/skyvault-$VERSION_NAME.apk" \
  "$BUILD/out/app-aligned.apk"

"$APKSIGNER" verify --print-certs "$BUILD/out/skyvault-$VERSION_NAME.apk" | head -5

mkdir -p "$HERE/dist"
cp "$BUILD/out/skyvault-$VERSION_NAME.apk" "$HERE/dist/skyvault-$VERSION_NAME.apk"
echo "==> $HERE/dist/skyvault-$VERSION_NAME.apk"

if [ "$BUNDLE" = "1" ]; then
  BUNDLETOOL="${BUNDLETOOL:-bundletool}"
  if [ ! -f "$BUNDLETOOL" ]; then
    echo "bundletool was not found - set BUNDLETOOL" >&2
    exit 1
  fi
  echo "==> building the bundle"
  "$AAPT2" link \
    --proto-format \
    -o "$BUILD/out/base.apk" \
    -I "$PLATFORM" \
    --manifest "$APP/AndroidManifest.xml" \
    --min-sdk-version "$MIN_SDK" \
    --target-sdk-version "$TARGET_SDK" \
    --version-code "$VERSION_CODE" \
    --version-name "$VERSION_NAME" \
    --auto-add-overlay \
    "$BUILD/compiled/resources.zip"
  python3 "$HERE/tools/make_module_zip.py" \
    "$BUILD/out/base.apk" "$BUILD/dex/classes.dex" "$BUILD/out/base.zip"
  java -jar "$BUNDLETOOL" build-bundle \
    --modules="$BUILD/out/base.zip" \
    --output="$BUILD/out/skyvault-$VERSION_NAME.aab"
  cp "$BUILD/out/skyvault-$VERSION_NAME.aab" "$HERE/dist/skyvault-$VERSION_NAME.aab"
  echo "==> $HERE/dist/skyvault-$VERSION_NAME.aab"
fi

ls -la "$HERE/dist/"
