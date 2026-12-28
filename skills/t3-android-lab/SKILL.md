---
name: t3-android-lab
description: Give a T3 Code agent Android phones, tablets, and cloud emulators to test any app on. Use to set up or pair a device, connect to one, run an Android emulator, or install, test, and debug an app on Android.
---

# Android lab in T3 Code

This is a global user skill. Resolve this directory's link to locate the lab repository. Run `<lab-repository>/bin/t3-android-lab --help` to discover commands; on Windows, run `<lab-repository>\bin\t3-android-lab.cmd`. The device inventory lives in that repository's ignored `devices.local.json`.

Pass `--json` whenever you parse command output, including under a pseudo-terminal.

Setup is complete when one device is connected and its screen is verified. The app under test keeps its own project, build, and development server.

If the app under test is T3 Code itself, read [the T3 Code sandbox](../../t3code/README.md) instead of the app steps below. Everything in `t3code/` serves only that case.

## Select a device

Read `device list --json` first. It combines the saved inventory with connection states reported by the local ADB server, without connecting to or probing phones. Prefer managed entries for tasks with no named device. Use an on-demand entry when the user selects it; being offline is normal and needs no recovery or health check. Keep device-specific preferences in local configuration or user instructions.

Availability does not describe ownership or data sensitivity. Either mode can contain important user data. Follow the user's task scope for app installs, account access, and data changes.

- For a new phone or tablet, follow [Onboard an Android device](../../docs/onboarding.md). Complete host registration, secure pairing, connection, and Device panel verification.
- For an emulator, follow [Android emulator in Heaven](../../docs/emulator.md). Entries with a `sandbox` field are emulators. A running one is charged, so create or start one only when the user asks for an emulator, and run `emulator stop <name>` when finished.
- For a managed device intended for unattended use, complete [unattended device setup](../../docs/unattended.md). Identify the actual model and OS, research its background and reboot restrictions, apply the relevant settings, and test recovery while the user can reach it. Record observed results and remaining manual dependencies locally. On-demand onboarding ends at connection and screen verification.

For ADB pairing, always pass `--code-file` using the secret file from `request_secret`. The hidden terminal prompt is for a human running the command directly. Avoid entering codes into chat or command arguments.

## Test an app

1. Run `device connect <name> --json`. Its `connected` value is the ADB serial. The command discovers a port if the saved one fails; `--no-discover` prevents scanning.
2. Build and install with the app project's own tools, targeted at that serial. `device list --json` names the ADB executable for a plain `adb -s <serial> install -r <apk>`. Emulators run x86_64 and need a build that includes it.
3. If the app loads code or data from a server on this computer, forward its port with `adb -s <serial> reverse tcp:<port> tcp:<port>`. Connecting sets no forwards, and a reconnect or restart clears them.
4. Call `device_list`, then `device_open` with the returned host and device IDs. Use its bound AgentDevice command for every launch, deep link, tap, text entry, setting, screenshot, and recording. ADB stays for logs, installs, forwards, and diagnostics the command cannot provide.
   - If `fill` reports `Android fill verification failed`, take a snapshot before retrying. The text may already be entered.
   - In PowerShell, escape the inner quotes of a selector value with spaces: `'label=\"Navigate up\"'`.
5. Check the requested behavior on the screen, and read logs with `adb -s <serial> logcat`.
6. Close your own AgentDevice session. Remove the forwards you added. Disconnect an on-demand device with `device disconnect <name>` unless the user wants it left connected.
