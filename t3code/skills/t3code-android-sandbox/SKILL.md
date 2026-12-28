---
name: t3code-android-sandbox
description: Test T3 Code's own mobile app from a T3 Code worktree, on an isolated backend with a reserved Android device. Use only when the app under test is T3 Code itself; every other app uses t3-android-lab.
---

# T3 Code sandbox on Android

This is a global user skill for people who develop T3 Code. It runs on Linux only. Resolve this directory's link to locate the lab repository. `<lab-command>` below is `<lab-repository>/bin/t3-android-lab`. Sandbox settings live in that repository's ignored `config.local.json`.

Select, connect, and drive the device as the `t3-android-lab` skill describes. This workflow takes precedence over `test-t3-mobile` for reservations, backend and data isolation, Metro, native installation, pairing, and cleanup. Consult that skill only for client test procedures when available.

Pass `--json` whenever you parse command output. `sandbox free` and timer commands always print JSON; `sandbox verify` prints `PASS` lines.

## Prepare a T3 worktree

For first-time sandbox setup or host reconfiguration, follow [the setup guide](../../README.md#set-up-a-machine). `sandbox setup --checkout <path> --device <name> --auth-file <path>` builds, starts, and verifies the isolated backend. Retries reuse saved settings and preserve sandbox authentication unless `--auth-file` is supplied.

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

Read [isolation constraints](../../isolation.md) before infrastructure changes and run `sandbox verify` against actual mounts and routes afterward. Device control and general debugging run on the host, outside that backend's isolation.

## Release

Close the AgentDevice session you opened using its bound command's `close`, then run `sandbox release --owner <thread-id>`, even if device cleanup failed. The lab reservation and AgentDevice ownership are separate. Release stops Metro and frees the reservation; the synthetic backend stays available.

For full sandbox shutdown, use `sandbox stop --owner <thread-id>` instead. It preserves sandbox data and credentials. The next `prepare` restarts the runtime. The independent `device stop` command disables the managed-device reconnect timer.
