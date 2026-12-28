"""The isolated sandbox for testing T3 Code itself. Loaded only by sandbox commands; the lab works without this directory."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import background
import devices
import lab

HOME = lab.ROOT / 't3code'
CONFIG = lab.ROOT / 'config.local.json'
CONTAINER = 't3-a54-sandbox'
IMAGE = 'localhost/t3-a54-sandbox:local'
VOLUME = 't3-a54-sandbox-home'
SERVICE = 't3-android-lab'

# Kotlin daemons and ninja's nproc+2 clang jobs can exhaust small hosts during native builds.
# A capped scope is killed instead of freezing the host, and two cores keep ninja at three jobs.
NATIVE_BUILD_LIMITS = ('systemd-run', '--user', '--scope', '--quiet', '-p', 'MemoryMax=10G', '-p', 'MemorySwapMax=1G',
                       'taskset', '-c', '0-1')


def native_build_env(adb):
    return {**os.environ,
            'PATH': str(Path(adb).parent) + os.pathsep + os.environ.get('PATH', ''),
            'GRADLE_OPTS': r'-Dorg.gradle.jvmargs=-Xmx2g\ -XX:MaxMetaspaceSize=768m -Dorg.gradle.workers.max=2 -Dorg.gradle.parallel=false',
            'ORG_GRADLE_PROJECT_kotlin.compiler.execution.strategy': 'in-process'}


def load_config():
    if not CONFIG.exists():
        raise lab.LabError('Sandbox is not configured (config.local.json is missing). Device commands work without it.',
                       't3-android-lab sandbox setup --checkout ~/git/t3code --device <name> --auth-file ~/.codex/auth.json',
                       't3-android-lab device list')
    return json.loads(CONFIG.read_text())


def git_common(worktree):
    package = worktree / 'package.json'
    if not package.exists() or json.loads(package.read_text()).get('name') != '@t3tools/monorepo':
        raise RuntimeError(f'Not a T3 Code checkout: {worktree}')
    return lab.expand(lab.run('git', '-C', worktree, 'rev-parse', '--path-format=absolute', '--git-common-dir', capture=True))


def validate_worktree(worktree, config):
    if git_common(worktree) != git_common(lab.expand(config['checkout'])):
        raise RuntimeError('This worktree is not part of the configured T3 Code repository.')


def sandbox_configuration(args):
    values = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    for key in ['checkout', 'device', 'serial', 'adb', 'codex_binary', 'backend_port', 'metro_port']:
        value = getattr(args, key, None)
        if value is not None:
            values[key] = str(value) if isinstance(value, Path) else value
    if getattr(args, 'device', None):
        values.pop('serial', None)
        values.pop('adb', None)
    elif getattr(args, 'serial', None):
        values.pop('device', None)
    values.setdefault('codex_binary', str(lab.expand(shutil.which('codex') or '~/.local/bin/codex')))
    values.setdefault('backend_port', 13775)
    values.setdefault('metro_port', 8081)
    if not values.get('checkout') or not (values.get('device') or values.get('serial')):
        raise lab.LabError('Sandbox setup needs a T3 checkout and a registered device.',
                       't3-android-lab sandbox setup --checkout ~/git/t3code --device <name> --auth-file ~/.codex/auth.json', exit_code=2)
    git_common(lab.expand(values['checkout']))
    if values.get('device'):
        inventory = devices.load()
        devices.get(inventory, values['device'])
        if getattr(args, 'adb', None):
            raise lab.LabError('Set the shared ADB path in the device inventory.', 't3-android-lab device adb <path>', exit_code=2)
        values.pop('adb', None)
        values.pop('serial', None)
    else:
        if not re.fullmatch(r'[A-Za-z0-9.\-]+:[0-9]{1,5}', values['serial']) or not 1 <= int(values['serial'].rsplit(':', 1)[1]) <= 65535:
            raise lab.LabError('Expected a host:port wireless ADB serial.', exit_code=2)
        values['adb'] = lab.adb_executable(values.get('adb') or devices.load()['adb'])
    if not all(1024 <= values[key] <= 65535 for key in ['backend_port', 'metro_port']) or values['backend_port'] == values['metro_port']:
        raise lab.LabError('Metro and backend ports must be distinct and between 1024 and 65535.', exit_code=2)
    return values


def sandbox_device(config):
    inventory = devices.load()
    device = devices.get(inventory, config['device'])
    return inventory, device


def install(config):
    for name in ['podman', 'systemctl', 'git', 'python3']:
        executable(name)
    for name in ['egress', 'ingress', 'logs']:
        directory = lab.STATE / name
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
    units = Path.home() / '.config/systemd/user'
    quadlets = Path.home() / '.config/containers/systemd'
    units.mkdir(parents=True, exist_ok=True)
    quadlets.mkdir(parents=True, exist_ok=True)
    if subprocess.run(['podman', 'volume', 'exists', VOLUME], capture_output=True).returncode:
        lab.run('podman', 'volume', 'create', VOLUME, capture=True)
    (quadlets / f'{SERVICE}-backend.container').write_text(f'''[Unit]
Description=Isolated T3 Code Android backend
Requires={SERVICE}-bridge.service
After={SERVICE}-bridge.service

[Container]
Image={IMAGE}
Pull=never
ContainerName={CONTAINER}
Network=none
UserNS=keep-id:uid=1000,gid=1000
User=1000:1000
DropCapability=all
NoNewPrivileges=true
ReadOnly=true
PidsLimit=256
PodmanArgs=--memory=3g --no-hosts
Tmpfs=/tmp:rw,nosuid,nodev,size=512m
Volume={VOLUME}:/home/node:U
Volume={lab.STATE}/egress:/egress:ro,z
Volume={lab.STATE}/ingress:/ingress:rw,z

[Service]
Restart=on-failure
RestartSec=5
StandardOutput=append:{lab.STATE}/logs/backend.log
StandardError=inherit

[Install]
WantedBy=default.target
''')
    (units / f'{SERVICE}-bridge.service').write_text(f'''[Unit]
Description=Restricted OpenAI proxy and Android sandbox ingress

[Service]
ExecStart=/usr/bin/python3 {background.unit_quote(HOME / 'lib/bridge.py')} --state-dir {background.unit_quote(lab.STATE)} --port {config['backend_port']}
Restart=on-failure
RestartSec=3
MemoryMax=256M
TasksMax=96
StandardOutput=append:{lab.STATE}/logs/bridge.log
StandardError=inherit

[Install]
WantedBy=default.target
''')
    (units / f'{SERVICE}-connect.service').write_text(f'''[Unit]
Description=Restore Android lab ADB connection and forwards

[Service]
Type=oneshot
ExecStart={background.unit_quote(lab.ROOT / 'bin/t3-android-lab')} sandbox keep-alive
TimeoutStartSec=40
''')
    (units / f'{SERVICE}-connect.timer').write_text(f'''[Unit]
Description=Keep Android lab device connected

[Timer]
OnStartupSec=30s
OnUnitInactiveSec=30s
AccuracySec=5s

[Install]
WantedBy=timers.target
''')
    background.systemctl('daemon-reload')
    background.systemctl('enable', '--now', f'{SERVICE}-bridge.service', f'{SERVICE}-connect.timer')
    background.systemctl('restart', f'{SERVICE}-bridge.service')
    return {'installed': True, 'repository': str(lab.ROOT), 'state': str(lab.STATE)}


def repair_bridge():
    """An update moved bridge.py. Point an installed service at it before the service next restarts."""
    unit = Path.home() / f'.config/systemd/user/{SERVICE}-bridge.service'
    old = background.unit_quote(lab.ROOT / 'lib/bridge.py')
    if unit.exists() and old in unit.read_text():
        unit.write_text(unit.read_text().replace(old, background.unit_quote(HOME / 'lib/bridge.py')))
        background.systemctl('daemon-reload')


def discover_serial(config):
    host = config['serial'].rsplit(':', 1)[0]
    # adbd often reopens its port a few seconds after a network change, so look twice.
    for attempt in range(2):
        if attempt:
            time.sleep(10)
        for port in lab.open_ports(host, lab.ADB_PORTS):
            serial = f'{host}:{port}'
            if lab.adb_ready(config['adb'], serial, attach=True):
                lab.save_json(CONFIG, {**load_config(), 'serial': serial})
                return serial
    return None


def connect(config, discover=True):
    if config.get('device'):
        inventory, _ = sandbox_device(config)
        serial = devices.connect(inventory, config['device'], discover=discover)['connected']
        adb = inventory['adb']
        config.update(adb=adb, serial=serial)
    else:
        adb, serial = config['adb'], config['serial']
    if not config.get('device') and not lab.adb_ready(adb, serial) and not lab.adb_ready(adb, serial, attach=True):
        serial = discover_serial(config) if discover else None
        if serial is None:
            raise lab.LabError('Phone is not connected. Turn on Wireless debugging and keep it on Tailscale; '
                           + ('no port on the phone accepted ADB.' if discover else 'run connect to find its new port.'),
                           't3-android-lab sandbox connect')
        config['serial'] = serial
    forwards = lab.run(adb, '-s', serial, 'reverse', '--list', capture=True).splitlines()
    for port in [config['metro_port'], config['backend_port']]:
        if not any(line.split()[-2:] == [f'tcp:{port}', f'tcp:{port}'] for line in forwards):
            lab.run(adb, '-s', serial, 'reverse', f'tcp:{port}', f'tcp:{port}', capture=True)
    return {'connected': serial, 'reverse_ports': [config['metro_port'], config['backend_port']]}


def executable(name):
    fallback = Path.home() / '.local/share/vite-plus/bin' / name
    return str(fallback) if not shutil.which(name) and fallback.exists() else lab.executable(name)


def validate_build(worktree, config):
    validate_worktree(worktree, config)
    marker = worktree / '.t3/setup-running'
    if marker.exists():
        raise RuntimeError('T3 worktree setup is marked as running. Wait for setup completion before building.')
    codex = lab.expand(config['codex_binary'])
    with codex.open('rb') as handle:
        if handle.read(4) != b'\x7fELF':
            raise RuntimeError('codex_binary must resolve to the Linux standalone Codex binary, not a shell or JavaScript wrapper.')
    if not (worktree / 'apps/server/node_modules/effect').exists():
        raise RuntimeError('Dependencies are missing. Run vp i --frozen-lockfile in the worktree first.')
    package = json.loads((worktree / 'package.json').read_text())
    node_version = package['engines']['node']
    if not re.fullmatch(r'\d+\.\d+\.\d+', node_version):
        raise RuntimeError('Expected an exact Node version in the T3 Code package.json engines.node field.')
    return codex, node_version


def build(worktree, config, owner=None):
    check_owner(owner, worktree)
    codex, node_version = validate_build(worktree, config)
    context = lab.STATE / 'image'
    context.mkdir(parents=True, exist_ok=True)
    config_file = lab.STATE / 'build.mjs'
    vite = (worktree / 'node_modules/vite-plus/dist/index.js').as_uri()
    pack_api = (worktree / 'node_modules/vite-plus/dist/pack.js').as_uri()
    # Relay, sign-in and telemetry values stay out of the sandbox. The kept ones hold channel names and T3's own source files.
    config_file.write_text('import {loadConfigFromFile} from ' + json.dumps(vite) + ';\n'
        + 'import {build} from ' + json.dumps(pack_api) + ';\n'
        + 'const loaded = await loadConfigFromFile({command:"build",mode:"production"}, '
        + json.dumps(str(worktree / 'apps/server/vite.config.ts')) + ');\n'
        + 'const pack=loaded.config.pack;\nawait build({...pack,config:false,outDir:'
        + json.dumps(str(context / 'dist')) + ',sourcemap:false,define:Object.fromEntries(Object.entries(pack.define).map(([key,value])=>[key,/CHANNEL|SERVER_ASSETS|MCP_EXTENSION/.test(key)?value:JSON.stringify("")]))});\n')
    log = lab.STATE / 'logs/build.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('w') as handle:
        result = subprocess.run([executable('node'), str(config_file)], cwd=worktree / 'apps/server', stdout=handle, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f'Backend bundle failed; see {log}.')
    selection = ('import {selectCliRuntimeExternalDependencies as select} from '
        + json.dumps((worktree / 'scripts/lib/cli-external-packages.ts').as_uri())
        + '; import fs from "node:fs"; const deps=JSON.parse(fs.readFileSync("package.json","utf8")).dependencies; console.log(JSON.stringify(select(deps)));')
    deps = json.loads(lab.run(executable('node'), '--input-type=module', '-e', selection, cwd=worktree / 'apps/server', capture=True))
    pinned = {name: json.loads((worktree / 'apps/server/node_modules' / name / 'package.json').read_text())['version'] for name in deps}
    (context / 'package.json').write_text(json.dumps({'private': True, 'type': 'module', 'dependencies': pinned}, indent=2))
    shutil.copy2(codex, context / 'codex')
    for name in ['Containerfile', 'start.sh']:
        shutil.copy2(HOME / 'container' / name, context / name)
    with log.open('a') as handle:
        result = subprocess.run(['podman', 'build', '--build-arg', 'NODE_VERSION=' + node_version, '--label', 't3.android-lab.worktree=' + str(worktree), '-t', IMAGE, str(context)], stdout=handle, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f'Container image build failed; see {log}.')
    return {'image': IMAGE, 'worktree': str(worktree), 'log': str(log)}


def reserved_by_other(session):
    until = time.strftime('%H:%M', time.localtime(session['expires_at']))
    return lab.LabError(f'Phone is reserved by {session["owner"]} for {session["worktree"]} until {until}. '
                    'Ask that T3 thread to release it, or wait: t3-android-lab sandbox free prints when it is available.',
                    't3-android-lab sandbox status', 't3-android-lab sandbox free')


def claim(worktree, owner, duration=lab.RESERVATION_HOURS, device=None):
    previous = lab.reservation()
    if previous and previous['owner'] != owner:
        raise reserved_by_other(previous)
    if previous and previous['worktree'] != str(worktree):
        raise lab.LabError('This owner already reserved another worktree. Release it before switching worktrees.',
                       f't3-android-lab sandbox release --owner {shlex.quote(owner)}')
    now = time.time()
    lab.save_json(lab.STATE / 'session.json', {'owner': owner, 'worktree': str(worktree), 'device': device, 'reserved_at': now,
                                       'expires_at': now + duration * 3600})


def extend(owner, duration):
    session = lab.reservation()
    if session is None or session['owner'] != owner:
        raise lab.LabError('Only a live reservation can be extended, by its owner. Run prepare to reserve again.',
                       f't3-android-lab sandbox prepare <worktree> --owner {shlex.quote(owner)} --hours {duration:g}')
    session['expires_at'] = time.time() + duration * 3600
    lab.save_json(lab.STATE / 'session.json', session)
    return describe(session)


def describe(session):
    return {**session, 'expires_in_minutes': round((session['expires_at'] - time.time()) / 60)} if session else None


def free():
    # A t3-watch check: silent while reserved, one line once the phone is available.
    return None if lab.reservation() else {'free': True}


def check_owner(owner, worktree=None):
    session = lab.reservation()
    if session and (session['owner'] != owner or (worktree is not None and session['worktree'] != str(worktree))):
        raise reserved_by_other(session)


def stop_metro():
    metro_active = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', f'{SERVICE}-metro.service']).returncode == 0
    if metro_active:
        background.systemctl('stop', f'{SERVICE}-metro.service')


def stop(owner=None):
    check_owner(owner)
    for suffix in ['connect.timer', 'connect.service', 'metro.service', 'backend.service', 'bridge.service']:
        unit = f'{SERVICE}-{suffix}'
        loaded = background.systemctl('show', unit, '--property=LoadState', '--value', capture=True)
        if loaded != 'not-found':
            background.systemctl('stop', unit)
            if background.systemctl('show', unit, '--property=ActiveState', '--value', capture=True) == 'failed':
                background.systemctl('reset-failed', unit)
    (lab.STATE / 'session.json').unlink(missing_ok=True)
    return {'stopped': True, 'data_preserved': True}


def register_demo_project():
    # The T3 CLI refuses to write state while a server owns it, so register in a one-off container.
    # On a new volume the folder does not exist until the backend first starts.
    demo = subprocess.run(['podman','run','--rm','--network=none','--userns=keep-id:uid=1000,gid=1000','--user=1000:1000',
                           '--cap-drop=all','--security-opt=no-new-privileges','-v',f'{VOLUME}:/home/node:U',IMAGE,
                           'sh','-c','mkdir -p "$1" && exec node /opt/t3/dist/bin.mjs project add --base-dir /home/node/t3-state --title "Sandbox Demo" "$1"',
                           'sh','/home/node/projects/demo'],
                          capture_output=True,text=True)
    message = demo.stdout + demo.stderr
    if demo.returncode and not re.search('ProjectAlreadyExistsError:|active project already exists', message):
        raise RuntimeError('Could not register the synthetic demo project: ' + message.strip())


def prepare(worktree, owner, config, duration=lab.RESERVATION_HOURS):
    validate_worktree(worktree, config)
    claim(worktree, owner, duration, config.get('device'))
    stop_metro()
    build(worktree, config, owner)
    background.systemctl('stop', f'{SERVICE}-backend.service')
    register_demo_project()
    background.systemctl('start', f'{SERVICE}-backend.service')
    connect(config)
    units = Path.home() / '.config/systemd/user'
    (units / f'{SERVICE}-metro.service').write_text(f'''[Unit]
Description=T3 Android Metro for reserved worktree

[Service]
WorkingDirectory={str(worktree / 'apps/mobile').replace('%', '%%')}
Environment=REACT_NATIVE_PACKAGER_HOSTNAME=127.0.0.1
Environment=PATH={Path(executable('vp')).parent}:{Path.home() / ".local/share/vite-plus/fallback-bin"}:/usr/local/bin:/usr/bin:/bin
ExecStart={background.unit_quote(executable('vp'))} run dev:client --max-workers 2 --port {config['metro_port']}
Restart=on-failure
RestartSec=5
StandardOutput=append:{lab.STATE}/logs/metro.log
StandardError=inherit
''')
    background.systemctl('daemon-reload')
    background.systemctl('restart', f'{SERVICE}-metro.service')
    lab.run(*NATIVE_BUILD_LIMITS, executable('vp'), 'run', 'mobile:install', 'android', config['serial'], cwd=worktree,
        env=native_build_env(config['adb']), stdout=sys.stderr)
    return {'owner': owner, 'worktree': str(worktree), 'metro': f'http://127.0.0.1:{config["metro_port"]}',
            'backend': f'http://127.0.0.1:{config["backend_port"]}', 'next': 'Use device_open and launch with its returned AgentDevice command. Run pair if this backend is not saved on the phone.'}


def read_auth(path):
    auth = json.loads(path.read_text())
    if not auth.get('tokens') or auth.get('OPENAI_API_KEY'):
        raise RuntimeError('Expected a ChatGPT Codex login with tokens and no API key.')
    selected = {key: auth[key] for key in ['auth_mode', 'last_refresh', 'tokens'] if key in auth}
    return json.dumps(selected)


def auth_import(path):
    selected = read_auth(path)
    lab.run('podman', 'exec', '-i', CONTAINER, 'sh', '-c', 'umask 077; mkdir -p "$CODEX_HOME"; cat > "$CODEX_HOME/auth.json"', input=selected, capture=True)
    return {'imported': 'Codex ChatGPT authentication only', 'destination': 'isolated container home volume'}


def setup(config, auth_file=None):
    check_owner(None)
    worktree = lab.expand(config['checkout'])
    validate_build(worktree, config)
    for name in ['podman', 'systemctl', 'git', 'python3', 'node', 'vp']:
        executable(name)
    lab.adb_executable(sandbox_device(config)[0]['adb'] if config.get('device') else config['adb'])
    if auth_file is not None:
        read_auth(auth_file)
    lab.save_json(CONFIG, config)
    build(worktree, config)
    install(config)
    background.systemctl('stop', f'{SERVICE}-backend.service')
    register_demo_project()
    background.systemctl('start', f'{SERVICE}-backend.service')
    if auth_file is not None:
        auth_import(auth_file)
    else:
        auth = subprocess.run(['podman', 'exec', CONTAINER, 'sh', '-c', 'test -s "$CODEX_HOME/auth.json"'], capture_output=True)
        if auth.returncode:
            raise lab.LabError('Sandbox services are installed, but no Codex login is imported.',
                           't3-android-lab sandbox setup --auth-file ~/.codex/auth.json')
    lab.run(sys.executable, HOME / 'lib/verify.py', stdout=sys.stderr)
    return {'setup': True, 'device': config.get('device'), 'authentication': 'imported' if auth_file else 'preserved',
            'verified': True, 'next': 't3-android-lab sandbox prepare <worktree> --owner <thread-id>'}


def pair(command, config, owner):
    check_owner(owner)
    url = f'http://127.0.0.1:{config["backend_port"]}'
    response = lab.run('podman', 'exec', CONTAINER, 'node', '/opt/t3/dist/bin.mjs', 'auth', 'pairing', 'create', '--base-dir', '/home/node/t3-state', '--base-url', url, '--ttl', '15m', '--label', 'android-lab', capture=True)
    pairing = next((line[len('Pair URL: '):] for line in response.splitlines() if line.startswith('Pair URL: ')), None)
    if not pairing:
        raise RuntimeError('Backend did not return a pairing credential.')
    deep = 't3code-dev://connections/new?' + urllib.parse.urlencode({'pairingUrl': pairing, 'autoConnect': '1'})
    result = subprocess.run([str(command), 'open', 'com.t3tools.t3code.dev', deep], capture_output=True)
    if result.returncode:
        raise RuntimeError('AgentDevice could not open the pairing route. Inspect the Device panel before retrying.')
    return {'paired_route_opened': True, 'credential_printed': False}


def wait_ready(config):
    target = f'http://127.0.0.1:{config["metro_port"]}/status'
    for _ in range(60):
        try:
            with urllib.request.urlopen(target, timeout=2) as response:
                if response.read() == b'packager-status:running':
                    return {'metro_ready': target}
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError(f'Metro did not become ready; inspect {lab.STATE / "logs/metro.log"}.')


PHONE_WOL = '/data/local/tmp/t3-wol'


def wake(config, mac):
    if not re.fullmatch(r'(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}', mac):
        raise RuntimeError('Expected a MAC address such as aa:bb:cc:dd:ee:ff.')
    serial = connect(config)['connected']
    adb = [config['adb'], '-s', serial]
    binary = lab.STATE / 'wol-arm64'
    source = HOME / 'tools/wol'
    if not binary.exists() or binary.stat().st_mtime < max(f.stat().st_mtime for f in source.iterdir()):
        lab.run(executable('go'), 'build', '-trimpath', '-ldflags=-s -w', '-o', binary, '.', cwd=source,
            env={**os.environ, 'CGO_ENABLED': '0', 'GOOS': 'linux', 'GOARCH': 'arm64'})
    local = hashlib.sha256(binary.read_bytes()).hexdigest()
    remote = subprocess.run([*adb, 'shell', f'sha256sum {PHONE_WOL} 2>/dev/null'], capture_output=True, text=True).stdout.split()
    if not remote or remote[0] != local:
        lab.run(*adb, 'push', binary, PHONE_WOL, capture=True)
        lab.run(*adb, 'shell', f'chmod 755 {PHONE_WOL}', capture=True)
    # 255.255.255.255 may leave through the VPN, so also target the Wi-Fi subnet's own broadcast address.
    wifi = lab.run(*adb, 'shell', 'ip -4 addr show wlan0', capture=True)
    broadcast = re.search(r'\bbrd (\S+)', wifi)
    if broadcast is None:
        raise RuntimeError('The phone is not on Wi-Fi, so it cannot reach a local network to wake.')
    sent = lab.run(*adb, 'shell', PHONE_WOL, mac, broadcast.group(1), capture=True)
    return {'woke': mac, 'via': serial, 'broadcast': broadcast.group(1), 'result': sent}


def keep_alive(config):
    # The timer only maintains a reserved phone on its saved port; scanning costs megabytes, so agents ask for it.
    path = lab.STATE / 'session.json'
    if not path.exists():
        return {'idle': True}
    if lab.reservation() is None:
        expired = json.loads(path.read_text())
        stop_metro()
        path.unlink()
        return {'expired': expired['owner']}
    return connect(config, discover=False)


def status(config):
    serial = config.get('serial')
    if config.get('device'):
        _, device = sandbox_device(config)
        serial = f'{device["host"]}:{device["port"]}' if device['port'] else None
    return {'repository': str(lab.ROOT), 'session': describe(lab.reservation()),
            'device': config.get('device'), 'serial': serial, 'backend_port': config['backend_port'], 'metro_port': config['metro_port'],
            'container': lab.run('podman', 'ps', '-a', '--filter', f'name=^{CONTAINER}$', '--format', '{{.State}}', capture=True) or 'absent',
            'services': {name: subprocess.run(['systemctl', '--user', 'is-active', f'{SERVICE}-{name}.service'],capture_output=True,text=True).stdout.strip() for name in ['backend','bridge','metro']}}


HELP = 'Test T3 Code itself, on Linux only. Other apps need just device and emulator.'


def parser(sub):
    for name, help_text in [('free', 'Compatibility watch check. Prefer sandbox free.'),
                            ('keep-alive', 'Compatibility timer entry point. Prefer sandbox keep-alive.')]:
        lab.command(sub, name, help_text, f't3-android-lab {name}', f't3-android-lab {name} --json')
    root = lab.command(sub, 'sandbox', HELP,
                      't3-android-lab sandbox setup --checkout ~/git/t3code --device lab-phone --auth-file ~/.codex/auth.json',
                      't3-android-lab sandbox prepare . --owner <thread-id>')
    commands = root.add_subparsers(dest='sandbox_action', required=True, metavar='<command>', title='sandbox commands')
    lab.command(commands, 'status', 'Show the sandbox reservation, configured phone, container, and services.',
            't3-android-lab sandbox status', 't3-android-lab sandbox status --json')
    lab.command(commands, 'connect', 'Restore sandbox ADB forwards; scan if the saved connection port fails.',
            't3-android-lab sandbox connect', 't3-android-lab sandbox connect --json')
    p = lab.command(commands, 'prepare', 'Reserve the phone and prepare a T3 worktree for testing.',
                't3-android-lab sandbox prepare . --owner <thread-id>',
                't3-android-lab sandbox prepare ~/git/t3code-wt --owner <thread-id> --hours 3')
    p.add_argument('worktree', nargs='?', default=Path.cwd(), type=lab.expand, metavar='<worktree>', help='T3 Code worktree; default: current directory.')
    p.add_argument('--owner', required=True, metavar='<thread-id>', help='Stable reservation owner, usually your T3 thread ID.')
    p.add_argument('--hours', type=lab.hours, default=lab.RESERVATION_HOURS, help=f'Reservation length; default: {lab.RESERVATION_HOURS} hours, maximum: {lab.MAX_RESERVATION_HOURS}. Renew with extend.')
    lab.command(commands, 'wait-ready', 'Wait up to one minute for Metro to be ready.',
            't3-android-lab sandbox wait-ready', 't3-android-lab sandbox wait-ready --json')
    p = lab.command(commands, 'pair', 'Open a sandbox pairing route using the bound AgentDevice command. For ADB pairing, use device pair.',
                't3-android-lab sandbox pair --owner <thread-id> --agent-device <returned-command>',
                't3-android-lab sandbox pair --owner <thread-id> --agent-device <returned-command> --json')
    p.add_argument('--agent-device', required=True, type=lab.expand, metavar='<returned-command>', help='Exact bound executable returned by device_open.')
    p.add_argument('--owner', required=True, metavar='<thread-id>', help='Current reservation owner.')
    p = lab.command(commands, 'extend', 'Extend this owner reservation from now.',
                't3-android-lab sandbox extend --owner <thread-id> --hours 2',
                't3-android-lab sandbox extend --owner <thread-id> --hours 4')
    p.add_argument('--owner', required=True, metavar='<thread-id>', help='Current reservation owner.')
    p.add_argument('--hours', type=lab.hours, default=lab.RESERVATION_HOURS, help=f'Hours from now; default: {lab.RESERVATION_HOURS}, maximum: {lab.MAX_RESERVATION_HOURS}.')
    p = lab.command(commands, 'release', 'Release this owner reservation and stop its Metro.',
                't3-android-lab sandbox release --owner <thread-id>', 't3-android-lab sandbox release --owner <thread-id> --json')
    p.add_argument('--owner', required=True, metavar='<thread-id>', help='Current reservation owner.')
    lab.command(commands, 'free', 'Watch check: print JSON only when unreserved; otherwise print nothing. Use status for a summary.',
            't3-android-lab sandbox free', 't3-android-lab sandbox free --json')
    p = lab.command(commands, 'wake', "Send a Wake-on-LAN packet from the sandbox phone onto its Wi-Fi network.",
                't3-android-lab sandbox wake aa:bb:cc:dd:ee:ff', 't3-android-lab sandbox wake aa:bb:cc:dd:ee:ff --json')
    p.add_argument('mac', metavar='<mac>', help='MAC address of the computer to wake.')
    p = lab.command(commands, 'build', 'Build a sanitized backend image from a T3 worktree.',
                't3-android-lab sandbox build .', 't3-android-lab sandbox build ~/git/t3code-wt --owner <thread-id>')
    p.add_argument('worktree', nargs='?', default=Path.cwd(), type=lab.expand, metavar='<worktree>', help='T3 Code worktree; default: current directory.')
    p.add_argument('--owner', metavar='<thread-id>', help='Required when this thread owns an active reservation.')
    p = lab.command(commands, 'stop', 'Stop lab services and the reservation timer; preserve data and credentials.',
                't3-android-lab sandbox stop', 't3-android-lab sandbox stop --owner <thread-id>')
    p.add_argument('--owner', metavar='<thread-id>', help='Required when this thread owns an active reservation.')
    for name, help_text in [('configure', 'Save sandbox settings without starting services.'),
                            ('setup', 'Configure, build, start, and verify the sandbox. Retry using saved settings.')]:
        p = lab.command(commands, name, help_text,
                    f't3-android-lab sandbox {name} --checkout ~/git/t3code --device lab-phone',
                    f't3-android-lab sandbox {name}' + (' --auth-file ~/.codex/auth.json' if name == 'setup' else ' --metro-port 8082'))
        p.add_argument('--checkout', type=lab.expand, metavar='<worktree>', help='T3 Code source checkout; required on first setup.')
        selection = p.add_mutually_exclusive_group()
        selection.add_argument('--device', metavar='<name>', help='Registered device name; uses its current saved host, port, and ADB path.')
        selection.add_argument('--serial', metavar='<host:connection-port>', help='Legacy direct ADB address. Prefer --device for registered devices.')
        p.add_argument('--adb', metavar='<path>', help='ADB executable for a legacy --serial configuration. Named devices use device adb.')
        p.add_argument('--codex-binary', type=lab.expand, metavar='<path>', help='Standalone Linux Codex ELF executable; default: codex on PATH, then ~/.local/bin/codex.')
        p.add_argument('--backend-port', type=int, help='Host backend port; default: saved setting, then 13775.')
        p.add_argument('--metro-port', type=int, help='Metro port; default: saved setting, then 8081.')
        if name == 'setup':
            p.add_argument('--auth-file', type=lab.expand, metavar='<path>', help='Import this Codex login explicitly. Omit to preserve existing sandbox authentication.')
    lab.command(commands, 'install', 'Install sandbox user services and the reservation reconnect timer.',
            't3-android-lab sandbox install', 't3-android-lab sandbox install --json')
    p = lab.command(commands, 'auth-import', 'Copy only a ChatGPT Codex login into the sandbox.',
                't3-android-lab sandbox auth-import ~/.codex/auth.json', 't3-android-lab sandbox auth-import <path> --json')
    p.add_argument('file', type=lab.expand, metavar='<path>', help='Existing Codex ChatGPT login file; never prints credentials.')
    lab.command(commands, 'verify', 'Check actual sandbox isolation without inference. Always prints PASS lines, including with --json.',
            't3-android-lab sandbox verify', 't3-android-lab sandbox verify --text')
    lab.command(commands, 'keep-alive', 'Reconnect a reserved phone on its saved port without scanning (timer). Always prints JSON.',
            't3-android-lab sandbox keep-alive', 't3-android-lab sandbox keep-alive --json')
    lab.skill_parser(commands, 't3-android-lab sandbox skill-install')


def release(owner):
    session = lab.STATE / 'session.json'
    if not session.exists():
        return {'released': True, 'already_released': True}
    previous = json.loads(session.read_text())
    if lab.reservation() and previous['owner'] != owner:
        raise reserved_by_other(previous)
    stop_metro()
    session.unlink()
    return {'released': True, 'owner': owner}


def dispatch(args):
    action = args.sandbox_action
    if action == 'skill-install':
        return lab.skill_install(args.directory, HOME / 'skills/t3code-android-sandbox')
    if not sys.platform.startswith('linux'):
        raise lab.LabError('The T3 Code sandbox needs Linux with Podman and systemd. Device and emulator commands work on this computer.',
                           't3-android-lab device list')
    if action in {'configure', 'setup'}:
        with lab.operation():
            check_owner(None)
            config = sandbox_configuration(args)
            if action == 'setup':
                return setup(config, args.auth_file)
            lab.save_json(CONFIG, config)
            return {'configured': str(CONFIG), 'device': config.get('device')}
    config = load_config()
    if action == 'verify':
        lab.run(sys.executable, HOME / 'lib/verify.py')
        return None
    if action == 'status':
        return status(config)
    if action == 'free':
        return free()
    if action == 'wait-ready':
        return wait_ready(config)
    with lab.operation():
        config = load_config()
        return {'connect': lambda: connect(config),
                'keep-alive': lambda: (repair_bridge(), keep_alive(config))[1],
                'wake': lambda: wake(config, args.mac),
                'extend': lambda: extend(args.owner, args.hours),
                'install': lambda: (check_owner(None), install(config))[1],
                'build': lambda: build(args.worktree, config, args.owner),
                'prepare': lambda: prepare(args.worktree, args.owner, config, args.hours),
                'stop': lambda: stop(args.owner),
                'auth-import': lambda: auth_import(args.file),
                'pair': lambda: pair(args.agent_device, config, args.owner),
                'release': lambda: release(args.owner)}[action]()
