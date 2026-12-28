# Test T3 Code itself

This directory is for people who develop [T3 Code](https://github.com/pingdotgg/t3code) and want to test its Android app from a worktree. **To test any other app, you need nothing here.** Follow the [main README](../README.md) instead. The lab's device and emulator commands work without this directory.

It adds the `sandbox` commands. They select a registered device, reserve it for one worktree, run that worktree's backend in an isolated container with synthetic projects, and serve the app from Metro. `sandbox setup` builds, starts, and verifies that environment. `sandbox prepare` switches worktrees and automatically checks whether the native client needs updating. The backend and app development server run on the Linux host. The Android app connects to them through ADB forwarding.

- [Isolation boundary](isolation.md): what the sandbox can access. Read it before infrastructure changes and [verify afterward](#check-and-recover).
- [Agent skill](skills/t3code-android-sandbox/SKILL.md): the agent's working procedure.

Run the examples from the repository root.

## Requirements

- A Linux host with a [connected device](../docs/onboarding.md) or [emulator](../docs/emulator.md).
- Rootless Podman 5 or newer with Quadlet and systemd user services.
- A T3 Code source checkout with dependencies installed, Node.js, and Vite+.
- A standalone Linux Codex binary with authentication for the isolated backend.
- Java and the Android SDK when building a native client.
- Go, only for the optional Wake-on-LAN helper that runs on the phone.

## Install the skill

```bash
bin/t3-android-lab skill-install
bin/t3-android-lab sandbox skill-install
```

The first command installs the general device skill, and the second adds the `t3code-android-sandbox` skill. Each links to this checkout, so keep it in place. After moving the repository, remove the old links and run both again.

## Update from an earlier version

The sandbox files moved into this directory. Commands, settings, the container, and its data are unchanged. The reconnect timer points the installed bridge service at its new path within a minute, without restarting it. Run `bin/t3-android-lab sandbox install` once while no reservation is active to restart the bridge with the updated code, and `bin/t3-android-lab sandbox skill-install` once to add the sandbox skill.

## Use the sandbox commands

`sandbox status` reports the reservation and local services; it does not probe the phone. `device pair` pairs ADB access; `sandbox pair` connects the Android app to its backend. `sandbox free` and timer commands retain JSON output regardless of format flags. `sandbox verify` always prints `PASS` lines. The old root `free` and `keep-alive` entry points remain available for existing watches and installed timers. [Use the commands](../docs/guide.md#use-the-commands) covers output, errors, and locking.

## Set up a machine

Complete [device onboarding](../docs/onboarding.md) and check the [requirements](#requirements). Install the T3 Code checkout's dependencies before building.

Set up the sandbox using the registered device name:

```bash
bin/t3-android-lab sandbox setup \
  --checkout ~/git/t3code \
  --device lab-phone \
  --codex-binary <path-to-standalone-codex> \
  --auth-file ~/.codex/auth.json \
  --json
```

`setup` validates build inputs, required executables, and the supplied login before saving configuration. It builds the backend, installs user services, registers the synthetic demo project, starts the updated backend, imports the supplied login, and runs the isolation verifier. Setup does not connect to the phone or start Metro. A live reservation blocks setup.

Settings are saved in the ignored `config.local.json`. Retry with `sandbox setup --json` to reuse them and preserve existing sandbox authentication. After a failure, correct the reported problem and retry; partial service changes can remain. Pass `--auth-file <path>` only to import or replace a login explicitly. If no login exists, setup prints the command to supply one. Credentials and their source path are not saved in sandbox configuration.

Use `sandbox configure` with the same settings flags to save changes without starting services. After changing ports or moving this repository, rerun `sandbox setup` and then `sandbox prepare`.

`config.example.json` shows the configuration fields. The Codex path must resolve to a native ELF binary rather than a shell or JavaScript wrapper. The backend build uses the Node version and runtime dependency versions from the selected T3 Code checkout.

Enable user lingering if the services must start without an interactive login. On systemd hosts, an administrator can run `loginctl enable-linger "$USER"`. The backend, restricted proxy, and ADB reconnect timer start at boot. Metro starts only when a worktree is reserved.

Setup succeeds only after isolation verification passes and a sandbox login is present. Continue with a worktree reservation to verify the Android client's connection.

### Connect the sandbox phone

Complete [device onboarding](../docs/onboarding.md) first. Select the registered name with `sandbox setup --device <name>` or `sandbox configure --device <name>`. The sandbox reads its host, saved connection port, and ADB executable from the device inventory. A saved port is optional; `sandbox connect` and `sandbox prepare` discover it when needed. The sandbox reconnect timer uses the inventory's saved port during an active reservation and never scans. Existing configurations with a direct `serial` and `adb` path continue to work; selecting a name replaces those settings.

An [emulator](../docs/emulator.md) is selected the same way. It needs an x86_64 native client, so a client cached for an ARM phone is not reused and the first `prepare` may build one. `sandbox connect` restores the lab's port forwards after an emulator restarts.

The sandbox has one selected phone, backend, and Metro instance per host. The device inventory can hold additional phones and tablets for general debugging.

Other T3 installations can use this machine as a remote device host. Alternatively, pair each device host directly. Reservations coordinate threads on one device host, so coordinate use explicitly across independent hosts.

## Test a worktree

Reserve the phone with your thread ID or another stable owner name:

```bash
bin/t3-android-lab sandbox status --json
bin/t3-android-lab sandbox prepare <worktree> --owner <thread-id> --json
bin/t3-android-lab sandbox wait-ready --json
```

`prepare` builds a sanitized backend image from this worktree, restarts the sandbox, switches Metro, installs the native client matching the checkout's fingerprint, and restores ADB forwarding. The default ports are 8081 for Metro and 13775 for the backend. The container itself listens on loopback port 13774 in its separate network namespace. A native build runs on two cores under a 10 GB memory cap. T3 Code's native installer checks the worktree fingerprint and installed app automatically. It keeps a matching client, installs a compatible cached build, or builds one when needed.

Build logs and Metro logs live under `.state/logs`. Resolve missing dependencies or a running T3 worktree setup before preparing the phone. An existing reservation owned by another thread blocks switching. The same owner may retry preparation in the same worktree after a failure. Reservations last two hours by default (`--hours`, at most twelve). The owner renews with `sandbox extend`. `sandbox free` prints one line only while no reservation holds the phone, which makes it a t3-watch check.

Open the phone through T3's Device panel using `device_open`. Use its returned AgentDevice command for every UI operation. Open T3 Code Dev with this URL, substituting the configured Metro port:

```text
t3code-dev://expo-development-client/?url=http%3A%2F%2F127.0.0.1%3A8081&disableOnboarding=1&disableAutoLaunch=1&disableFab=1
```

If the sandbox connection is not saved on the phone, run `sandbox pair` with the exact bound AgentDevice executable. It creates a short-lived credential and opens the pairing route without printing the credential.

```bash
bin/t3-android-lab sandbox pair --owner <thread-id> --agent-device <returned-bound-command> --json
```

The Sandbox Demo project contains a synthetic README and a local Git repository. It has no remotes. Use this project or create other dummy projects inside the container. The backend volume survives container restarts and image rebuilds.

Preparation is verified when Metro reports ready and the Android client shows the synthetic Sandbox Demo project through the isolated backend. Complete the requested app checks before releasing the reservation.

When testing is complete:

```bash
bin/t3-android-lab sandbox release --owner <thread-id>
```

Release stops Metro and frees the reservation. The sandbox backend remains available. An interrupted thread's reservation is retained until it expires, so another thread cannot silently take over its phone. On expiry the reconnect timer stops its Metro and frees the phone.

## Stop the lab

```bash
bin/t3-android-lab sandbox stop
bin/t3-android-lab sandbox status
```

`stop` shuts down Metro, the backend container, the host bridge, and the ADB reconnect timer. It preserves the home volume, Codex login, images, phone pairing, and installed client. Repeating it is safe. An active reservation requires its owner's `--owner <thread-id>`. Close your own AgentDevice session first if you opened one.

The next `prepare` restarts the runtime and reconnect timer. Services configured for boot still start after a host reboot.

## Move to another machine

Clone this repository and repeat machine setup, device pairing, and global skill installation. Authenticate Codex on the new host and import only its login file. Create fresh synthetic state rather than copying an old container home volume.

The native-client fingerprint cache is managed by T3 Code. The setup does not require copying Android build outputs, ADB private keys, Codex history, T3 state, or other credentials into Git.

## Check and recover

```bash
bin/t3-android-lab sandbox verify
python3 -m unittest discover -s t3code/tests -p 'test_*.py'
systemctl --user status t3-android-lab-backend.service t3-android-lab-bridge.service
systemctl --user restart t3-android-lab-backend.service
```

The verifier checks actual container mounts, capabilities, synthetic project roots, blocked direct routes, proxy restrictions, and allowed OpenAI HTTPS. It does not run paid inference. Follow [the isolation reference](isolation.md) before changing the container boundary.

Codex usage limits are account limits. A successful login does not guarantee another inference request is available. Renew credentials with `auth-import` only when authentication needs renewal. Credentials are never synchronized back to the host.

## Wake a device on the phone's network

`t3-android-lab sandbox wake <mac>` sends a Wake-on-LAN magic packet from the phone onto the Wi-Fi network it is on. The phone's own `nc` cannot broadcast, so the lab builds a small sender from `t3code/tools/wol` with Go, copies it to `/data/local/tmp` when it changed, and sends to both `255.255.255.255` and the Wi-Fi subnet's broadcast address. The target needs Wake-on-LAN enabled in its firmware or network settings. It needs no reservation, since it does not touch Metro.
