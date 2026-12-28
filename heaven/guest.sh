#!/bin/bash
# Runs as root inside a nested Heaven sandbox. lib/emulator.py uploads and calls it.
# A Heaven snapshot of a finished setup is reused while this file is unchanged.
set -euo pipefail
export ANDROID_HOME=/work/sdk ANDROID_AVD_HOME=/work/avd
export PATH=$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH
IMAGE='system-images;android-36;google_apis;x86_64'
TOOLS=commandlinetools-linux-13114758_latest.zip
SERIAL=emulator-5554
SAVED=lab

setup() {
  [ -e /work/setup-done ] && return
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq openjdk-21-jdk-headless unzip libpulse0 libgl1 libnss3 libxcomposite1 libxcursor1 \
    libxi6 libxtst6 libasound2t64 libxkbfile1 libxcb-cursor0 >/dev/null
  rm -rf $ANDROID_HOME $ANDROID_AVD_HOME
  mkdir -p $ANDROID_HOME/cmdline-tools $ANDROID_AVD_HOME
  curl -fsSo /tmp/tools.zip https://dl.google.com/android/repository/$TOOLS
  unzip -q /tmp/tools.zip -d $ANDROID_HOME/cmdline-tools
  mv $ANDROID_HOME/cmdline-tools/cmdline-tools $ANDROID_HOME/cmdline-tools/latest
  local bin=$ANDROID_HOME/cmdline-tools/latest/bin
  (yes || true) | $bin/sdkmanager --licenses >/dev/null
  $bin/sdkmanager platform-tools emulator 'platforms;android-36' "$IMAGE" >/dev/null
  echo no | $bin/avdmanager create avd -n lab -k "$IMAGE" -d pixel_7 >/dev/null
  touch /work/setup-done
}

booted() { [ "$(timeout 5 adb -s $SERIAL shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ]; }

boot() {
  booted && return
  pkill -f qemu-system || true
  local load=-no-snapshot-load
  [ -d $ANDROID_AVD_HOME/lab.avd/snapshots/$SAVED ] && load="-snapshot $SAVED"
  # A damaged saved state makes the emulator start Android from its disk instead.
  setsid nohup emulator -avd lab -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect \
    -memory 3072 -cores 4 $load -no-snapshot-save >/work/emulator.log 2>&1 </dev/null &
  local deadline=$((SECONDS + 150))
  until booted; do
    if [ $SECONDS -ge $deadline ]; then tail -20 /work/emulator.log >&2; exit 1; fi
    sleep .5
  done
}

save() {
  booted || { echo 'Android is not running.' >&2; exit 1; }
  # The console prints KO on failure but adb still exits 0.
  adb -s $SERIAL emu avd snapshot save $SAVED | tr -d '\r' | grep -qx OK
  sync
}

shutdown_emulator() {
  adb -s $SERIAL emu kill >/dev/null || true
  for _ in $(seq 40); do pgrep -f qemu-system >/dev/null || break; sleep .25; done
  sync
}

# Heaven's end time gives programs two seconds, too little to save Android.
save_in() {
  systemctl stop 'lab-save-*.timer'
  systemd-run --quiet --collect --unit="lab-save-$(date +%s%N)" --on-active="$1" --timer-property=AccuracySec=1s \
    /bin/bash /work/guest.sh save
}

# A scheduled save and a stop must not overlap. -o keeps the ADB server from holding the lock.
case $1 in
  setup) setup ;;
  boot) boot ;;
  save | shutdown) exec flock -o /work/lock bash "$0" "$1-locked" ;;
  save-locked) save ;;
  shutdown-locked) shutdown_emulator ;;
  save-in) save_in "$2" ;;
  *) echo "Unknown action: $1" >&2; exit 2 ;;
esac
