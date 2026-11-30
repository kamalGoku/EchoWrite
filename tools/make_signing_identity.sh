#!/bin/bash
# Creates a self-signed code-signing identity "EchoWrite Local Signing" in your
# login keychain (this Mac only, never uploaded). install.sh signs
# EchoWrite.app with it, so macOS recognises every rebuild as the same app and
# Accessibility / Microphone permissions survive rebuilds (ad-hoc signing
# changes the app's identity on every build).
#
#   ./tools/make_signing_identity.sh        # once; macOS asks for your password to trust it
#
# Remove later: Keychain Access → login → My Certificates → "EchoWrite Local Signing" → Delete.
set -euo pipefail
NAME="EchoWrite Local Signing"
KC="$HOME/Library/Keychains/login.keychain-db"
if security find-identity -v -p codesigning | grep -q "\"$NAME\""; then
  echo "already set up: $NAME"; exit 0
fi
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/cfg" <<EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
EOF
# macOS's own LibreSSL: its .p12 files import cleanly into the keychain
/usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$TMP/cfg" \
  -keyout "$TMP/key.pem" -out "$TMP/cert.pem" 2>/dev/null
PASS=$(/usr/bin/openssl rand -hex 16)
/usr/bin/openssl pkcs12 -export -inkey "$TMP/key.pem" -in "$TMP/cert.pem" -name "$NAME" \
  -out "$TMP/id.p12" -passout "pass:$PASS"
# -T: codesign may use the key without a keychain prompt on every build
security import "$TMP/id.p12" -k "$KC" -P "$PASS" -T /usr/bin/codesign >/dev/null
echo "Trusting the certificate for code signing — macOS will ask for your login password…"
security add-trusted-cert -r trustRoot -p codeSign -k "$KC" "$TMP/cert.pem"
security find-identity -v -p codesigning | grep "\"$NAME\"" && echo "done: $NAME"
