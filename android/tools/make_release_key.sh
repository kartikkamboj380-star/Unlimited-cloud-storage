#!/usr/bin/env bash
#
# Creates the key that signs the release of SkyVault.
#
# The key is the one that signs every package of the app - it has to stay
# the same, otherwise the phone refuses to install the new version over the
# old one. It is kept in the repository of the project, so that the release
# can be built again by anybody and by the pipeline.
#
# Usage: android/tools/make_release_key.sh
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/../release/skyvault-release.jks"

if [ -f "$OUT" ]; then
  echo "the key already exists: $OUT"
  exit 0
fi

if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/keytool" ]; then
  KEYTOOL="$JAVA_HOME/bin/keytool"
else
  KEYTOOL="$(command -v keytool)"
fi

mkdir -p "$(dirname "$OUT")"
"$KEYTOOL" -genkeypair \
  -keystore "$OUT" \
  -storepass skyvault-release-2024 \
  -keypass skyvault-release-2024 \
  -alias skyvault \
  -keyalg RSA \
  -keysize 4096 \
  -validity 10950 \
  -dname "CN=SkyVault, OU=SkyVault, O=SkyVault, L=Internet, C=DE"

echo "created $OUT"
