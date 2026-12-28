# Android emulator in Heaven

The lab can run Google's Android emulator in a [Heaven](https://heaven.dev) sandbox and register it as an ordinary device. T3 Code's Device tools, `device connect`, and the development sandbox then use it by name, as they do a phone. It runs Android 16 (API 36) on x86_64 with software graphics.

Use a real phone for anything that depends on speed, the GPU, the camera, vendor Android changes, or ARM code. Scrolling on the emulator drops frames. The app's code also travels from this computer to Heaven on each full reload, so a reload depends on your upload speed.

## Requirements

- The `hvn` CLI, signed in, and Heaven's SSH key. `hvn sandbox ssh --setup` creates the key and adds one `Include` line to `~/.ssh/config`.
- A systemd user session, which keeps the SSH tunnel open.
- `ffmpeg` with the `libx264` encoder on T3 Code's `PATH`. Without it, T3 Code lists the emulator but cannot open it. Fedora's `ffmpeg-free` lacks this encoder. `create` and `start` print a warning when it is missing.

No Tailscale, pairing code, or wireless debugging is involved. The emulator has no public address.

## Use an emulator

```bash
bin/t3-android-lab emulator create cloud --json
bin/t3-android-lab emulator stop cloud --json
bin/t3-android-lab emulator start cloud --hours 3 --json
bin/t3-android-lab emulator list --json
bin/t3-android-lab emulator delete cloud --json
```

- `create` installs Android once, then keeps that clean setup as a Heaven snapshot named `t3-android-lab-…`. Later emulators start from it. A change to `heaven/guest.sh` causes one new setup.
- `stop` saves Android's memory and disk, then stops the sandbox. `start` returns to that moment, with apps still open. If saving fails, `stop` reports it and leaves the emulator running. `stop --discard` stops anyway.
- `start` on a running emulator moves its end time to `--hours` from now. While a thread has the emulator reserved, it can only move later, and `stop` and `delete` are refused.
- After a restart, app port forwards are gone. `sandbox connect` or `sandbox prepare` restores the lab's own; repeat any `adb reverse` you ran yourself.
- `device connect cloud` restores a dropped connection. It never starts a stopped sandbox, and neither do the lab's timers.

Creation and start succeed when the result names a `connected` address. Pass that address to `device_open`.

To use it for T3 Code development, select it with `sandbox configure --device cloud`, then follow [Test a worktree](guide.md#test-a-worktree). The emulator needs an x86_64 native client, so a client cached for an ARM phone is not reused and the first `prepare` may build one.

## Cost and end time

A running emulator is charged at Heaven's `medium` rate, printed as `dollars_per_hour`. A stopped one is free. Nested sandboxes cannot pause, which is why the lab saves Android and stops instead.

Each run ends by itself after `--hours` (two by default, between a quarter and twelve). Android is saved two minutes before that. Changes made in those last two minutes are lost. Heaven also stops a sandbox after 15 minutes without use. An open connection counts as use, so this applies only when the connection is gone, for example because this computer is off. That stop does not save Android: the next `start` returns to the last saved state.

## Data

The sandbox's disk holds everything on the emulator, including app logins, until `emulator delete`. The reusable setup snapshot is taken before any app is installed. Remove it with `hvn sandbox snapshots` and `hvn sandbox delete-snapshot <name>` when no longer needed.
