# Match only the new Xiaomi dialog created by this request.
wake_id() {
 sed -n 's/.*"header":{"id":"\([0-9a-f]*\)","name":"Recognize".*/\1/p' /tmp/mico_aivs_lab/event.log 2>/dev/null | tail -n 1
}
ask_once() {
 umask 077
 old=$(wake_id)
 rm -f /tmp/lx06-next
 if test ! -e /tmp/mipns/mute; then
  test ! -e /tmp/mipns/mute && test "$(voip_helper -e query)" = idle &&
    ubus -S call microphone status | grep -Fq 'status\":0' || return 1
  ubus -t 3 -S call pnshelper event_notify '{"src":1,"event":0}' | grep -q '"code":0' || return 1
  for delay in $(seq 1 46); do
   sleep 0.12
   current=$(wake_id)
   if [ -n "$current" ] && [ "$current" != "$old" ]; then
    printf '%s %s\n' "$(date +%s)" "$current" >/tmp/lx06-next
    # Only this recognition ID is eligible. Hermes GenerateSpeak has its own ID.
    if [ -x /tmp/lx06-kws/lxguard ]; then
     if [ "$LX06_WAKE_STREAM" = 1 ]; then
      /tmp/lx06-kws/lxguard "$current" </dev/null &
     else
      /tmp/lx06-kws/lxguard "$current" </dev/null >/dev/null 2>&1 &
     fi
    fi
    return 0
   fi
  done
 fi
 return 1
}
