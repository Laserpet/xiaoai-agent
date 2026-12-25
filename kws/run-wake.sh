#!/bin/sh
# The audio routing override is private to pns and lxwake and lives in tmpfs.
set -e
cd /tmp/lx06-kws
umask 077
case "${1:-run}" in
 run|far) test -s /data/lx06-wake/voice.bin ;;
 enroll) : ;;
 *) exit 2 ;;
esac
grep -q LX06 /usr/share/mico/version
grep -Fq '1.94.41' /usr/share/mico/version
test -x ./lxwake
test -x ./lxguard
test -d /tmp/tts || mkdir -m 755 /tmp/tts
export LX06_WAKE_STREAM=1
test ! -e /tmp/lx06-wake-disable
test -z "$(pidof lxwake arraywake || :)"
# The XiaoAi process uses hw:0,3 for capture AND notify -> dmixer -> hw:0,2
# for its acknowledgement. Keep dmixer on the physical playback PCM.
if ! grep -q MMAP_INTERLEAVED /proc/asound/card0/pcm3c/sub0/hw_params ||
   ! grep -q 'type hw card 0 device 2' routing.conf 2>/dev/null; then
 test ! -e /tmp/mipns/mute
 test "$(voip_helper -e query)" = idle
 ubus -S call microphone status | grep -Fq 'status\":0'
 pidof mipns-xiaomi >/dev/null
 grep -q '1.94.41' /usr/share/mico/version
sed 's|pcm "hw:0,2"|pcm { type hw card 0 device 2 }|' /etc/asound.conf >routing.conf.new
sed 's|"/etc/asound.conf"|"/tmp/lx06-kws/routing.conf"|' /usr/share/alsa/alsa.conf >shared.conf.new
grep -q 'type hw card 0 device 2' routing.conf.new
grep -q '/tmp/lx06-kws/routing.conf' shared.conf.new
mv routing.conf.new routing.conf
cat >>shared.conf.new <<'ALSA'
pcm.lxshare {
 type dsnoop
 ipc_key 13261
 slave {
  pcm { type hw card 0 device 3 }
  format S16_LE
  rate 48000
  channels 8
  period_size 512
  buffer_size 8192
 }
}
pcm.!hw {
 @args [ CARD DEV SUBDEV ]
 @args.CARD { type string }
 @args.DEV { type integer }
 @args.SUBDEV { type integer default -1 }
 type plug
 slave.pcm lxshare
}
pcm.lxkws {
 type plug
 slave.pcm lxshare
 ttable.0.0 1
}
ALSA
mv shared.conf.new shared.conf
dd if=/dev/zero bs=3200 count=1 2>/dev/null | ALSA_CONFIG_PATH=/tmp/lx06-kws/shared.conf aplay -q -D notify -f S16_LE -c1 -r16000 -t raw
sed '/^_start_mipns_xiaomi()/,/^}/s|^    procd_set_param nice$|    procd_set_param env ALSA_CONFIG_PATH=/tmp/lx06-kws/shared.conf\n    procd_set_param nice|' /etc/init.d/pns >pns
grep -q ALSA_CONFIG_PATH pns
test ! -f /tmp/mipns/mute
test "$(voip_helper -e query)" = idle
 sh /etc/rc.common /tmp/lx06-kws/pns restart >/dev/null 2>&1
 sleep 9
 if ! grep -q MMAP_INTERLEAVED /proc/asound/card0/pcm3c/sub0/hw_params || ! pidof mipns-xiaomi >/dev/null; then
  /etc/init.d/pns restart >/dev/null 2>&1
  touch /tmp/lx06-wake-disable
  echo LX06_FALLBACK
  exit 6
 fi
fi
export ALSA_CONFIG_PATH=/tmp/lx06-kws/shared.conf
if test "${1:-run}" != run; then
  test ! -L /data/lx06-wake
  mkdir -p /data/lx06-wake
  chmod 700 /data/lx06-wake
  test ! -e /tmp/mipns/mute
  test "$(voip_helper -e query)" = idle
  ubus -S call microphone status | grep -Fq 'status\":0'
  if test "$1" = enroll; then
    name=voice
    ./lxwake enroll
  else
    name=far
    test ! -e far.finish
    ./arraywake far
  fi
  test -s "$name.candidate"
  dest=/data/lx06-wake/$name.bin
  test ! -L "$dest" && test ! -L "$dest.new" || exit 1
  test ! -L "$dest.previous" || exit 1
  if test -f "$dest"; then cp "$dest" "$dest.previous"; fi
  if test "$name" = voice && test -f /data/lx06-wake/far.bin; then
    # A near-field enrollment can change the phrase. Never keep an old far phrase active.
    mv /data/lx06-wake/far.bin /data/lx06-wake/far.bin.previous
  fi
  cp "$name.candidate" "$dest.new"
  chmod 600 "$dest.new"
  mv "$dest.new" "$dest"
  rm -f "$name.candidate"
  echo "Saved $name features"
  exit 0
fi
(while sleep 8; do echo LX06_ALIVE || exit; done) &
heart=$!
trap 'kill "$heart" 2>/dev/null || :' EXIT
listen_keyword() {
 if test -x ./arraywake && test -s /data/lx06-wake/far.bin; then
  echo LX06_ARRAY
  ./arraywake && return 0 || rc=$?
  case "$rc" in 6|7) :;; *) return "$rc";; esac
 fi
 echo LX06_MONO
 ./lxwake
}
listen_keyword | while IFS= read -r msg; do
 case "$msg" in
  LX06_ARRAY|LX06_MONO) echo "$msg";;
  ready) echo LX06_LISTENING;;
  WAKE)
   # The selected recorder owns both the chime and the capture window.
   if test -e /tmp/mipns/mute || test "$(voip_helper -e query)" != idle ||
      ! ubus -S call microphone status | grep -Fq 'status\":0'; then
    continue
   fi
   echo LX06_REQUEST;;
 esac
done
exit 7
