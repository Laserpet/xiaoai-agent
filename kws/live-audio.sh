#!/bin/sh
# stdout: 16 kHz interleaved microphone and loudspeaker reference.
# stdin: 16 kHz mono playback. No files contain audio.
set -eu
cd /tmp/lx06-kws
test ! -e /tmp/mipns/mute
test "$(voip_helper -e query)" = idle
ubus -S call microphone status | grep -Fq 'status\":0'
umask 077
cfg=$(mktemp /tmp/lx06-kws/duplex.XXXXXX)
mic= out= guard=
cleanup() {
  for pid in $mic $out $guard; do kill "$pid" 2>/dev/null || :; done
  rm -f "$cfg"
}
trap cleanup EXIT
trap 'exit 1' HUP TERM INT
cat shared.conf >"$cfg"
cat >>"$cfg" <<'ALSA'
pcm.lxduplex {
 type plug
 slave.pcm lxshare
 ttable.0.0 1
 ttable.1.6 0.5
 ttable.1.7 0.5
}
ALSA
export ALSA_CONFIG_PATH="$cfg"
timeout -t 2 aplay -q -D notify ./hermes.wav </dev/null >/dev/null
test ! -e /tmp/mipns/mute
exec 3<&0
aplay -q -D notify -t raw -f S16_LE -c 1 -r 16000 -F 40000 -B 160000 -d 185 <&3 >/dev/null &
out=$!
exec 3<&-
arecord -q -D lxduplex -t raw -f S16_LE -r 16000 -c 2 -F 20000 -B 160000 -d 185 </dev/null &
mic=$!
(
  while kill -0 "$mic" 2>/dev/null && kill -0 "$out" 2>/dev/null; do
    test ! -e /tmp/mipns/mute || break
    sleep 0.08
  done
  kill "$mic" "$out" 2>/dev/null || :
) </dev/null >/dev/null 2>&1 &
guard=$!
wait "$mic"
