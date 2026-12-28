# Use the Android lab

Use this guide from a coding agent in T3 Code. Run CLI examples from the repository root. The [README](../README.md#requirements) lists requirements, and the [lab skill](../skills/t3-android-lab/SKILL.md) gives the agent its procedure for testing an app.

## Use a device

For a new device, complete [onboarding](onboarding.md) first. For an existing entry, read its status and connect by name:

```bash
bin/t3-android-lab device list --json
bin/t3-android-lab device connect <name> --json
```

`device connect` tries the saved port before discovering a replacement on that device. Use `--port <connection-port>` to supply a known port or `--no-discover` to prevent scanning. Background timers never scan. Connection sets no app port forwards.

Use T3 Code's `device_list`, `device_open`, and the returned bound AgentDevice command to inspect the selected device. Access is verified when the connection succeeds and you can inspect its screen. An inventory entry or ADB pairing alone does not prove screen control.

Close the AgentDevice session you opened when finished. Use `device disconnect <name>` to end its ADB connection. `device remove <name>` removes local configuration without revoking Android pairing. To revoke access, forget this host on the device's Wireless debugging screen.

The optional `device install` timer reconnects managed entries on saved ports. It is a systemd user timer on Linux and a scheduled task named `t3-android-devices` on Windows, where it runs while you are signed in and writes its latest result to `.state/reconnect.log`. `device stop` disables that timer. For unattended managed devices, complete [device-specific recovery setup](unattended.md), including verification of the separate device timer.

Device inventory is stored in `devices.local.json`, which is local and ignored by Git. [devices.example.json](../devices.example.json) shows its fields.

## Use the commands

Run `bin/t3-android-lab --help` to find a command, then add `--help` to that command for options and examples. On Windows, replace `bin/t3-android-lab` in every example with `bin\t3-android-lab.cmd`.

Results use readable text on a terminal and JSON when piped. Agents and scripts that parse results should pass `--json`, including when running in a terminal. Use `--text` to force readable output. Both flags work at any command level; the last one wins.

```bash
bin/t3-android-lab device list --text
bin/t3-android-lab device connect --help
bin/t3-android-lab emulator list --json
```

`device list` reports ADB connection state, not network reachability. It reads the existing local ADB server without starting or restarting it. A disconnected entry may still be reachable; connect it by name. Matching uses the registered host spelling without DNS lookups. Connections made outside the lab using another IP address or hostname alias may not match. Unsupported or remote ADB server sockets show unknown status.

The only prompt is the hidden pairing code, shown when stdin and stderr are terminals and `--code-file` is omitted. Agents use `--code-file <path>` or `--code-file -` to stay noninteractive.

Errors go to stderr, with retry commands where available. Exit codes are 0 for success, 1 for an operation failure, and 2 for invalid arguments. Timer commands retain JSON output regardless of format flags.

When another lab operation holds the shared lock, timer commands exit successfully with `{"skipped": "operation-in-progress"}`. The next timer run retries. Interactive mutations still fail with retry guidance while the lock is held.

## Develop the lab

The tests in `tests` cover devices and emulators, and run on Linux and Windows. Those in `t3code/tests` cover the T3 Code sandbox and run on Linux only. A test keeps the general code, skill, and guides free of sandbox instructions.

### Check publication contents

Install [Gitleaks](https://github.com/gitleaks/gitleaks), then run:

```bash
python3 scripts/audit-publication.py
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 -m unittest discover -s t3code/tests -p 'test_*.py' -v
```

The audit scans all reachable Git history and a snapshot of tracked and unignored files. It also checks that local configuration, runtime state, and common credential files stay excluded. Review any findings before publishing. Passing a secret scanner does not prove the absence of every private value.
