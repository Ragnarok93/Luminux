#!/usr/bin/env bash
# Run on the repository owner's trusted computer. This does not build an APK.
set -euo pipefail
umask 077
repo=Ragnarok93/Luminux
dir="$HOME/.luminux-signing"
for tool in gh keytool openssl base64; do command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }; done
gh auth status >/dev/null
mkdir -p "$dir"
cd "$dir"
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "Refusing to store the key inside a repository." >&2
  exit 1
fi
secrets=$(gh secret list -R "$repo")
variables=$(gh variable list -R "$repo")
if [[ ! -f luminux.p12 ]]; then
  if [[ -e password || "$variables" == *LUMINUX_CERT_SHA256* || "$secrets" == *LUMINUX_KEYSTORE* ]]; then
    echo "Existing signing configuration detected. Restore the original backup first." >&2
    exit 1
  fi
  openssl rand -hex 32 > password
  keytool -genkeypair -alias luminux -storetype PKCS12 -keystore luminux.p12 \
    -storepass:file password -keyalg RSA -keysize 4096 -validity 18000 -dname "CN=Luminux Android"
fi
digest=$(keytool -exportcert -alias luminux -keystore luminux.p12 -storepass:file password |
  openssl dgst -sha256 -r | cut -d ' ' -f1)
if [[ "$variables" == *LUMINUX_CERT_SHA256* ]]; then
  pin=$(gh variable get LUMINUX_CERT_SHA256 -R "$repo")
  [[ "$pin" == "$digest" ]] || { echo "Certificate mismatch. Restore the original key." >&2; exit 1; }
elif [[ "$secrets" == *LUMINUX_KEYSTORE* ]]; then
  echo "Signing secrets already exist without a certificate pin. Check the original certificate first." >&2
  exit 1
else
  gh variable set LUMINUX_CERT_SHA256 --body "$digest" -R "$repo"
fi
base64 < luminux.p12 | tr -d '\n' | gh secret set LUMINUX_KEYSTORE_B64 -R "$repo"
tr -d '\r\n' < password | gh secret set LUMINUX_KEYSTORE_PASSWORD -R "$repo"
echo "Configured certificate SHA-256 $digest"
echo "Back up $dir securely offline. Never commit it or share it in chat."
