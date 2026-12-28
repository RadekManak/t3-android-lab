# T3 Code Android lab

Give your T3 Code coding agent access to real Android phones, tablets, and cloud emulators, so it can test any app on them. This agent-written lab manages pairing and connections. T3 Code's Device tools provide app interaction and screenshots.

**T3 Code is required for the supported workflow.** It hosts the coding-agent session and exposes the Device tools the agent uses to open and control devices. The lab's installed skill gives the agent its setup and operating instructions.

## How it works

The agent runs the lab's Python CLI on a Linux or Windows computer, the device host. Tailscale provides a private network between that host and the Android device. Paired wireless Android Debug Bridge (ADB) provides debugging access, and `device connect <name>` discovers changed connection ports.

T3 Code's Device tools handle app interaction and screenshots. ADB handles logs, installs, and port forwarding. Your app keeps its own build and development server. You handle the initial Android settings and authentication until remote access is available.

## Requirements

- T3 Code with Device tools available to your coding agent.
- A Linux or Windows device host with Python 3.9 or newer, Git, Android SDK Platform-Tools (`adb`), and Tailscale.
- An Android phone or tablet with Wireless debugging enabled, connected to Wi-Fi and the same tailnet as the host.

ADB is a host dependency and is not bundled with this repository. For an emulator in place of a phone, see [its requirements](docs/emulator.md#requirements).

## Get started

Clone the repository on your device host and install the agent skill.

On Linux:

```bash
git clone https://github.com/RadekManak/t3-android-lab.git
cd t3-android-lab
bin/t3-android-lab skill-install
```

On Windows:

```powershell
git clone https://github.com/RadekManak/t3-android-lab.git
cd t3-android-lab
bin\t3-android-lab.cmd skill-install
```

This links `~/.agents/skills/t3-android-lab` to this checkout as a global user skill. Keep the checkout in place. Use `--directory ~/.codex/skills` if that is where your agent reads skills.

Then ask your T3 Code agent to use the `t3-android-lab` skill to set up a device and test your app.

- [Device onboarding](docs/onboarding.md): host prerequisites, secure pairing, and optional managed-device recovery.
- [Android emulator in Heaven](docs/emulator.md): a cloud emulator for when no phone is free, with its cost, limits, and commands.
- [Unattended device setup](docs/unattended.md): model-specific research, recovery settings, and tests for managed devices left unattended.
- [Guide](docs/guide.md): device commands, output, and developing the lab.
- [Agent skill](skills/t3-android-lab/SKILL.md): the agent's procedure for selecting a device and testing an app.

## Testing T3 Code itself

People who develop T3 Code can test its own app against an isolated backend. That needs more software, runs on Linux only, and is set up separately. See [t3code/README.md](t3code/README.md). Nothing in that directory is installed or used by the steps above.

## License and authorship

Written primarily by coding agents and intended primarily for coding agents.

[MIT licensed](LICENSE). T3 Code, Codex, KeepADB, Tailscale, and other dependencies retain their own licenses. Their binaries and credentials are not included here.
