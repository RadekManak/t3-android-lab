"""Android emulators in Heaven sandboxes, reached as ordinary inventory devices through an SSH tunnel."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import time

import background
import devices
import lab

GUEST = lab.ROOT / 'heaven/guest.sh'
PORT = 5555
SAVE_BEFORE_END = 120
MIN_HOURS = .25
SETUP_HINT = 'hvn sandbox ssh --setup'


def hvn(*args, capture=True):
    return lab.run(lab.executable('hvn'), 'sandbox', *args, capture=capture)


def status(sandbox):
    return json.loads(hvn('status', sandbox, '--json'))


def guest(sandbox, *args):
    return hvn('exec', sandbox, '--', shlex.join(['bash', '/work/guest.sh', *args]))


def get(config, name):
    device = devices.get(config, name)
    if not device.get('sandbox'):
        raise lab.LabError(f'{name} is not a Heaven emulator.', 't3-android-lab emulator list')
    return device


def ssh_config():
    root = Path(os.environ['LOCALAPPDATA'] if lab.WINDOWS else os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    path = root / 'heaven/ssh/config'
    if not path.exists():
        raise lab.LabError('Heaven has no SSH key on this computer. Its setup also adds one Include line to ~/.ssh/config.', SETUP_HINT)
    return path


def loopback(sandbox):
    """An address of its own per sandbox, so another checkout's emulator never answers on it."""
    a, b, c = hashlib.sha256(sandbox.encode()).digest()[:3]
    return f'127.{64 + a % 128}.{b}.{1 + c % 254}'


def listening(host):
    try:
        with socket.create_connection((host, PORT), timeout=1):
            return True
    except OSError:
        return False


def close_tunnel(device):
    background.stop_tunnel(device['sandbox'])


def open_tunnel(device):
    """Whether the tunnel is open. It cannot open to a stopped sandbox."""
    if listening(device['host']):
        return True
    close_tunnel(device)
    background.start_tunnel(device['sandbox'], [
        lab.executable('ssh'), '-F', str(ssh_config()), '-S', 'none', '-o', 'ControlMaster=no', '-o', 'BatchMode=yes',
        '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=15', '-N',
        '-L', f'{device["host"]}:{PORT}:127.0.0.1:{PORT}', f'{device["sandbox"]}.hvn'])
    # Windows takes a second to report a closed port, so limit the time instead of the attempts.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if listening(device['host']):
            return True
        time.sleep(.25)
    return False


def attach(adb, name, device):
    """Connect ADB through the tunnel. Never starts the sandbox, so timers cannot start a charge."""
    serial = f'{device["host"]}:{PORT}'
    for _ in range(4):
        if not open_tunnel(device):
            break
        if lab.adb_ready(adb, serial, attach=True):
            return serial
        # After a drop, ADB keeps an offline entry and SSH can keep a dead connection open.
        subprocess.run([adb, 'disconnect', serial], capture_output=True)
        close_tunnel(device)
        time.sleep(1)
    close_tunnel(device)
    raise lab.LabError(f'{name} is not reachable. Its Heaven sandbox may be stopped.',
                       f't3-android-lab emulator start {shlex.quote(name)}', 't3-android-lab emulator list')


def video_warning():
    ffmpeg = os.environ.get('SERVE_EMU_FFMPEG') or shutil.which('ffmpeg')
    if ffmpeg:
        found = subprocess.run([ffmpeg, '-hide_banner', '-encoders'], capture_output=True, text=True)
        if re.search(r'^\s*V\S*\s+libx264\s', found.stdout, re.MULTILINE):
            return {}
    return {'warning': 'T3 Code cannot show an emulator until ffmpeg with the libx264 encoder is on its PATH.'}


def base_prefix():
    return 't3-android-lab-' + hashlib.sha256(GUEST.read_bytes()).hexdigest()[:12] + '-'


def base_snapshot():
    snapshots = json.loads(hvn('snapshots', '--json'))['snapshots']
    return next((s['snapshot'] for s in snapshots
                 if s['snapshot'].startswith(base_prefix()) and s['state'] == 'ready'), None)


def moment(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def seconds_until(value):
    return (moment(value) - datetime.now(timezone.utc)).total_seconds()


def limit(name, sandbox, hours):
    """End the run this many hours from now. Only a longer run is allowed while a thread has it reserved."""
    info, seconds = status(sandbox), hours * 3600
    if info['state'] != 'running':
        hvn('start', sandbox, '--stop-after', f'{int(seconds)}s')
        return
    if info['stop_at'] and seconds_until(info['stop_at']) > seconds:
        check_unreserved(name)
    hvn('update', sandbox, '--stop-after', f'{int(seconds - seconds_until(info["started_at"]))}s')


def wait_running(sandbox):
    for _ in range(300):
        state = status(sandbox)['state']
        if state == 'running':
            return
        time.sleep(1)
    raise RuntimeError(f'Heaven has not started the sandbox; it is {state}.')


def bring_up(config, name, hours):
    device = get(config, name)
    sandbox = device['sandbox']
    adb = lab.adb_executable(config['adb'])
    ssh_config()
    limit(name, sandbox, hours)
    hvn('upload', sandbox, '/work/guest.sh', GUEST)
    guest(sandbox, 'setup')
    guest(sandbox, 'boot')
    info = status(sandbox)
    guest(sandbox, 'save-in', f'{int(max(seconds_until(info["stop_at"]) - SAVE_BEFORE_END, 1))}s')
    serial = attach(adb, name, device)
    return {'emulator': name, 'connected': serial, 'sandbox': sandbox, 'stops_at': info['stop_at'],
            'dollars_per_hour': info['cost']['per_hour_micros'] / 1e6, **video_warning()}


def create(config, name, hours):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
        raise lab.LabError('Use lowercase letters, numbers, and hyphens for an emulator name.', exit_code=2)
    if name in config['devices']:
        raise lab.LabError(f'{name} is already registered.', f't3-android-lab emulator start {name}')
    config['adb'] = lab.adb_executable(config['adb'])
    ssh_config()
    base = base_snapshot()
    source = ['--snapshot', base] if base else ['medium', 'nested']
    sandbox = json.loads(hvn('create', *source, '--detach', '--json', '--name', f'android-{name}',
                             '--label', 'repo:t3-android-lab', '--label', 'purpose:test', '--idle-timeout', '15m',
                             '--stop-after', f'{int(hours * 3600)}s'))['sandbox']
    # Registered before it runs, so a failure leaves a sandbox that start can finish or delete can remove.
    config['devices'][name] = {'host': loopback(sandbox), 'port': PORT, 'mode': 'on-demand', 'sandbox': sandbox}
    lab.save_json(devices.CONFIG, config)
    try:
        wait_running(sandbox)
        if not base:
            hvn('upload', sandbox, '/work/guest.sh', GUEST)
            for action in ['setup', 'boot', 'save', 'shutdown']:
                guest(sandbox, action)
            hvn('stop', sandbox)
            hvn('snapshot', sandbox, base_prefix() + str(int(time.time())))
        return {**bring_up(config, name, hours), 'reused_setup': bool(base)}
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise lab.LabError(f'Setup of {name} did not finish, and its sandbox may be charged: {error}',
                           f't3-android-lab emulator start {name}', f't3-android-lab emulator delete {name}') from error


def check_unreserved(name):
    session = lab.reservation()
    # A reservation made by an earlier version names no device, so it may hold this one.
    if session and session.get('device', name) == name:
        until = time.strftime('%H:%M', time.localtime(session['expires_at']))
        raise lab.LabError(f'{name} is reserved by {session["owner"]} until {until}. Ask that thread to release it.')


def disconnect(config, device):
    """Best effort: nothing on this computer may keep a charged sandbox running."""
    try:
        subprocess.run([lab.adb_executable(config['adb']), 'disconnect', f'{device["host"]}:{PORT}'],
                       capture_output=True, timeout=15)
        close_tunnel(device)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        pass


def stop(config, name, discard=False):
    device = get(config, name)
    check_unreserved(name)
    sandbox = device['sandbox']
    save = not discard and status(sandbox)['state'] == 'running'
    if save:
        try:
            guest(sandbox, 'save')
        except RuntimeError as error:
            raise lab.LabError(f'Android was not saved, so {name} is still running and charged: {error}',
                               f't3-android-lab emulator stop {name} --discard') from error
    disconnect(config, device)
    if save:
        try:
            guest(sandbox, 'shutdown')
        except RuntimeError:
            pass  # Android is saved; stopping the charge matters more than a clean exit.
    hvn('stop', sandbox)
    return {'stopped': name, 'android_saved': save, 'charged': False}


def delete(config, name):
    device = get(config, name)
    check_unreserved(name)
    disconnect(config, device)
    # Deleting by ID succeeds again for a sandbox that is already gone.
    hvn('delete', device['sandbox'])
    del config['devices'][name]
    lab.save_json(devices.CONFIG, config)
    return {'deleted': name}


def inventory(config):
    result = {}
    for name, device in config['devices'].items():
        if device.get('sandbox'):
            result[name] = {'serial': f'{device["host"]}:{PORT}', 'sandbox': device['sandbox']}
            try:
                info = status(device['sandbox'])
                result[name].update(state=info['state'], charged=info['state'] == 'running', stops_at=info['stop_at'])
            except RuntimeError as error:
                result[name].update(state='unknown', error=str(error))
    return {'emulators': result}


def run_hours(value):
    value = lab.hours(value)
    if value < MIN_HOURS:
        raise argparse.ArgumentTypeError(f'choose at least {MIN_HOURS} hours, enough to boot and save Android')
    return value


def parser(sub):
    root = lab.command(sub, 'emulator', 'Run Android emulators in Heaven sandboxes. A running one is charged; a stopped one is free.',
                       't3-android-lab emulator create cloud', 't3-android-lab emulator stop cloud',
                       't3-android-lab emulator start cloud --hours 3')
    commands = root.add_subparsers(dest='emulator_action', required=True, metavar='<action>', title='actions')
    for action, help in [('create', 'Create, boot, and connect an emulator. The first one takes a few minutes; later ones reuse its setup.'),
                         ('start', 'Start and connect an emulator where stop left it. On a running one, move its end time.'),
                         ('stop', 'Save Android, then stop the sandbox and its charge.'),
                         ('delete', 'Delete an emulator with everything on it.')]:
        p = lab.command(commands, action, help, f't3-android-lab emulator {action} cloud', f't3-android-lab emulator {action} cloud --json')
        p.add_argument('name', metavar='<name>', help='Local device name.')
        if action in {'create', 'start'}:
            p.add_argument('--hours', type=run_hours, default=lab.RESERVATION_HOURS,
                           help=f'Stop by itself this many hours from now; default: {lab.RESERVATION_HOURS}, minimum: {MIN_HOURS}, maximum: {lab.MAX_RESERVATION_HOURS}.')
        if action == 'stop':
            p.add_argument('--discard', action='store_true', help='Stop without saving; the next start returns to the last saved state.')
    lab.command(commands, 'list', 'Show each emulator, whether it is charged, and when it stops.',
                't3-android-lab emulator list', 't3-android-lab emulator list --json')


def dispatch(args):
    config = devices.load()
    action = args.emulator_action
    if action == 'list':
        return inventory(config)
    if action == 'create':
        return create(config, args.name, args.hours)
    if action == 'start':
        return bring_up(config, args.name, args.hours)
    if action == 'stop':
        return stop(config, args.name, args.discard)
    return delete(config, args.name)
