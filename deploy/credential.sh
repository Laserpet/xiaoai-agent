#!/usr/bin/env bash
# Initialize a missing encrypted credential. Never overwrite a key that protects stored state.
set -euo pipefail
set +x
umask 077
cd /
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 1; }
key=${1:-}
case "$key" in
  speaker.key|go.key|brave.key|history.key|tasks.key) dir=/etc/lx06-bridge ;;
  cache.key) dir=/etc/lx06-outlook ;;
  ha.key) dir=/etc/lx06-home ;;
  *) echo "Unknown credential name" >&2; exit 2 ;;
esac
mkdir -p "$dir"
out="$dir/$key.cred"
if [[ -e $out || -L $out ]]; then echo "$out already exists" >&2; exit 1; fi
tmp=$(mktemp -d "$dir/.new.XXXXXXXX")
trap 'rm -f "$tmp/data"; rmdir "$tmp"' EXIT
source_key() {
  case "$key" in
    speaker.key)
      [[ $# -eq 2 && $2 = /* && -s $2 ]] || { echo 'Give the absolute path to the dedicated SSH key' >&2; return 1; }
      ssh-keygen -y -P '' -f "$2" >/dev/null
      cat "$2" ;;
    history.key|tasks.key|cache.key)
      /usr/bin/python3 -I -c 'import base64,secrets,sys; sys.stdout.buffer.write(base64.urlsafe_b64encode(secrets.token_bytes(32)))' ;;
    *)
      read -rsp "Enter $key: " value </dev/tty
      echo >&2
      [[ -n "$value" ]] || return 1
      printf '%s' "$value" ;;
  esac
}
source_key "$@" | systemd-creds encrypt --with-key=host --name="$key" - "$tmp/data"
chmod 600 "$tmp/data"
ln "$tmp/data" "$out"
echo "Created $out"
