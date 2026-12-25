#!/usr/bin/env bash
# Called by the owner on the Linux server. Never read a private key into a shell variable.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Run with sudo' >&2; exit 1; }
[[ $# -eq 2 && ( $2 == enroll || $2 == far ) ]] || { echo 'Usage: enroll.sh HOST enroll|far' >&2; exit 2; }
host=$1
/usr/bin/python3 -I -c 'import ipaddress,sys
ip=ipaddress.IPv4Address(sys.argv[1])
if not any(ip in ipaddress.ip_network(n) for n in ["10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"]):
    raise SystemExit("Expected a private LAN IPv4 address")' "$host"
if systemctl is-active --quiet lx06-wake || [[ -d /run/lx06-voice-trial ]]; then
  echo "Stop lx06-wake and lx06-voice-trial before enrolling." >&2
  exit 1
fi
echo 'Wait for ready, pause one second, then repeat only the wake phrase.'
exec systemd-run --wait --collect --pipe --quiet --unit=lx06-enroll \
  -p DynamicUser=yes -p User=lx06enroll -p UMask=0077 -p ProtectSystem=strict \
  -p NoNewPrivileges=yes -p ProtectHome=yes -p PrivateTmp=yes -p PrivateDevices=yes \
  -p LoadCredentialEncrypted=speaker.key:/etc/lx06-bridge/speaker.key.cred \
  -p "Environment=LX06_HOST=$host" \
  /usr/bin/python3 -I -B -u /opt/lx06-bridge/wake.py "$2"
