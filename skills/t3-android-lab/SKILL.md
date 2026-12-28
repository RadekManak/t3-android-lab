---
name: t3-android-lab
description: Onboard and debug remote Android phones and tablets in T3 Code over Tailscale, or test T3 Code worktrees against the isolated Android lab backend. Use for device pairing, managed versus on-demand availability, Android diagnostics, and sandbox worktree testing.
---

# Android lab in T3 Code

This is a global user skill. Resolve this file's symlink to locate the lab repository. Run `<lab-repository>/bin/t3-android-lab --help` to discover commands. Machine settings and device inventory live in that repository's ignored `config.local.json` and `devices.local.json`.

Pass `--json` whenever you parse command output, including under a pseudo-terminal. Terminal output otherwise defaults to readable text. `sandbox free` and timer commands always retain JSON output; `sandbox verify` prints `PASS` lines.

## Select the task and device

Read `device list --json` first. It combines the saved inventory with connection states reported by the local ADB server, without connecting to or probing phones. Prefer managed entries for tasks with no named device. Use an on-demand entry when the user selects it; being offline is normal and needs no recovery or health check. Named CLI commands work the same in either mode. Keep device-specific preferences in local configuration or user instructions.

Availability does not describe ownership or data sensitivity. Either mode can contain important user data. Follow the user's task scope for app installs, account access, and data changes.

- For a new device, follow [Onboard an Android device](../../docs/onboarding.md). Complete host registration, secure pairing, connection, and Device panel verification.
- For an emulator in a Heaven sandbox, follow [Android emulator in Heaven](../../docs/emulator.md). Entries with a `sandbox` field are emulators. A running one is charged, so create or start one only when the user asks for an emulator, and run `emulator stop <name>` when finished.
- For a managed device intended for unattended use, including an unattended sandbox, complete [unattended device setup](../../docs/unattended.md). Identify the actual model and OS, research its background and reboot restrictions, apply the relevant settings, and test recovery while the user can reach it. Record observed results and remaining manual dependencies locally. On-demand onboarding ends at connection and screen verification; skip unattended setup for those devices.
- For general debugging, use `device connect <name>` and T3's Device tools. This path needs no T3 checkout, container, Metro, or Codex authentication. It sets no app port forwards. Read logs with ADB targeted to the connected serial. Close your own AgentDevice session afterward. Disconnect an on-demand device when the requested session ends unless the user wants it left connected.
- For T3 Code development, use the sandbox workflow below. It takes precedence over `test-t3-mobile` for reservations, backend and data isolation, Metro, native installation, pairing, and cleanup. Consult that skill only for client test procedures when available.

Always use `device_open` and its returned bound AgentDevice command for device interaction. Use ADB for logs, installs, builds, forwarding, and diagnostics the command cannot provide. A named `device connect <name>` discovers a port if the saved one fails or is missing. Use `--no-discover` to prevent scanning; timers never scan.

For ADB pairing, always pass `--code-file` using the secret file from `request_secret`. The hidden terminal prompt is for a human running the command directly. Avoid entering codes into chat or command arguments.

## Prepare a T3 worktree

For first-time sandbox setup or host reconfiguration, follow [the setup guide](../../docs/guide.md#set-up-a-machine). `sandbox setup --checkout <path> --device <name> --auth-file <path>` builds, starts, and verifies the isolated backend. Retries reuse saved settings and preserve sandbox authentication unless `--auth-file` is supplied.

Run `sandbox status --json` first. Its `device` names the selected inventory entry; `serial` reports its saved address when known. Legacy configurations may select a raw serial. Check that the selected device is intended; selecting an on-demand device requires an explicit request too. The sandbox has one shared backend and Metro per host.

Reserve with your T3 thread ID as owner, obtained from context or `orchestrator_capabilities().parentThreadId`:

```bash
<lab-command> sandbox prepare <worktree> --owner <thread-id> [--hours 2]
<lab-command> sandbox wait-ready
```

Reservations last two hours by default, at most twelve. Only the owner can extend with `sandbox extend --owner <thread-id> --hours <n>`. On expiry the sandbox timer stops Metro and frees the reservation.

An existing reservation blocks switching. Read the owning thread with `t3_thread_read` and ask it with `t3_thread_send` to release the phone if it looks finished. Keep the reservation until its owner releases it or it expires. A one-shot watch can wait for `<lab-command> sandbox free`, which prints only when unreserved.

`prepare` builds the isolated backend from the worktree, switches Metro, installs the matching cached native client, and restores ADB forwards. It starts no real agent turns. Native builds use two cores and a 10 GB memory cap. T3 Code's native installer checks the fingerprint and installed client automatically, reusing a compatible installation or cached build before building.

Wait for running dependency setup. Otherwise install missing dependencies with `vp i --frozen-lockfile` before preparation. Worktree validation still restricts sandbox builds to the configured T3 checkout; the skill itself is available globally.

## Launch and verify

Call `device_list`, then `device_open` for the configured serial and host. Use only its returned bound command for launches, deep links, input, screenshots, and recordings. If asleep, use that command's `hardware-button wake`, then dismiss a swipe lock with a swipe.

Read Metro's port from `sandbox status`. Open `com.t3tools.t3code.dev` with the development-client URL for `http://127.0.0.1:<metro-port>`, adding `disableOnboarding=1&disableAutoLaunch=1&disableFab=1`. A cold `--relaunch` can recover a blank screen after Metro was interrupted.

If the backend connection is missing, run:

```bash
<lab-command> sandbox pair --owner <thread-id> --agent-device <returned-bound-command>
```

The helper keeps credentials out of stdout. Verify the synthetic Sandbox Demo project appears. Use Replay or synthetic fixtures for routine tests. Run paid inference only when the task depends on a real provider, and report usage limits instead of retrying them.

## Keep the sandbox boundary

The backend contains synthetic projects and its own copy of a Codex ChatGPT login. Keep host homes, live T3 databases, real workspaces, other credentials, and container-management sockets outside it. Use `sandbox auth-import` only for explicit login renewal. Keep the restricted proxy allowlist unchanged for unrelated network failures.

Read [isolation constraints](../../docs/isolation.md) before infrastructure changes and run `sandbox verify` against actual mounts and routes afterward. Device control and general debugging run on the host, outside that backend's isolation.

## Release

Close the AgentDevice session you opened using its bound command's `close`, then run `sandbox release --owner <thread-id>`, even if device cleanup failed. The lab reservation and AgentDevice ownership are separate. Release stops Metro and frees the reservation; the synthetic backend stays available.

For full sandbox shutdown, use `sandbox stop --owner <thread-id>` instead. It preserves sandbox data and credentials. The next `prepare` restarts the runtime. The independent `device stop` command disables the managed-device reconnect timer.
