"""Shared parts of the lab and its command line. T3 Code's own test sandbox lives in t3code/ and loads only on demand."""
import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.state'
T3CODE = ROOT / 't3code/lib'
SANDBOX_COMMANDS = {'sandbox', 'free', 'keep-alive'}
WINDOWS = os.name == 'nt'


def run(*args, cwd=None, capture=False, input=None, env=None, stdout=None):
    result = subprocess.run([str(a) for a in args], cwd=cwd, encoding='utf-8', errors='replace',
                            capture_output=capture, input=input, env=env, stdout=stdout)
    if result.returncode:
        detail = result.stderr.strip() if capture else ''
        raise RuntimeError(f'Command failed ({result.returncode}): {args[0]}' + (f': {detail}' if detail else ''))
    return result.stdout.strip() if capture else None


class LabError(RuntimeError):
    def __init__(self, message, *hints, exit_code=1):
        super().__init__(message)
        self.hints = hints
        self.exit_code = exit_code


class OperationBusy(LabError):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, examples=(), **kwargs):
        self.examples = examples
        epilog = 'Examples:\n' + '\n'.join('  ' + example for example in examples)
        if kwargs.get('epilog'):
            epilog += '\n\n' + kwargs['epilog']
        kwargs['epilog'] = epilog
        kwargs.setdefault('formatter_class', argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)
        self.add_argument('--json', dest='output_format', action='store_const', const='json',
                          default=argparse.SUPPRESS, help='Print JSON (default when piped).')
        self.add_argument('--text', dest='output_format', action='store_const', const='text',
                          default=argparse.SUPPRESS, help='Print readable text (default on a terminal).')

    def error(self, message):
        self.print_usage(sys.stderr)
        example = '\nExample:\n  ' + self.examples[0] if self.examples else ''
        self.exit(2, f'Error: {message}{example}\nRun {self.prog} --help for details.\n')


def command(sub, name, help, *examples):
    return sub.add_parser(name, help=help, description=help, examples=examples)


def output(value, args, render):
    action = getattr(args, args.action.replace('-', '_') + '_action', None)
    key = f'{args.action} {action}' if action else args.action
    machine_only = action in {'keep-alive', 'free'}
    output_format = getattr(args, 'output_format', None) or ('text' if sys.stdout.isatty() else 'json')
    if machine_only or output_format == 'json':
        print(json.dumps(value, ensure_ascii=False))
    else:
        print(render(key, value))


def expand(path):
    return Path(path).expanduser().resolve()


def default_adb():
    if found := shutil.which('adb'):
        return os.path.abspath(found)
    sdk_roots = [os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT'),
                 Path.home() / 'Android/Sdk', Path.home() / 'android-sdk',
                 Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk' if os.environ.get('LOCALAPPDATA') else None]
    for root in sdk_roots:
        if root:
            candidate = Path(root).expanduser() / 'platform-tools' / ('adb.exe' if WINDOWS else 'adb')
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return os.path.abspath(candidate)
    return None


def adb_executable(value):
    candidate = value or default_adb()
    found = shutil.which(str(Path(candidate).expanduser())) if candidate else None
    if found:
        return os.path.abspath(found)
    message = f'ADB executable is missing or not executable: {value}. ' if value else 'ADB was not found on PATH or in an Android SDK. '
    raise LabError(message + 'Install Android SDK Platform-Tools '
                   '(https://developer.android.com/tools/releases/platform-tools), then save its path.',
                   't3-android-lab device adb /path/to/platform-tools/adb')


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix=path.name + '.', suffix='.tmp', delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(json.dumps(value, indent=2) + '\n')
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


if WINDOWS:
    import msvcrt

    def lock(handle):
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def lock(handle):
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def operation():
    # On Windows this mode names only the owner, which is the Administrators group when created elevated.
    # That locks out the user's own timer. The folder is already private in a user profile.
    STATE.mkdir(parents=True, exist_ok=True, mode=0o777 if WINDOWS else 0o700)
    with (STATE / 'operation.lock').open('a') as handle:
        try:
            lock(handle)
        except (BlockingIOError, PermissionError):
            raise OperationBusy('Another lab operation is running. Retry after it completes.') from None
        yield


def executable(name):
    if found := shutil.which(name):
        return found
    raise RuntimeError(f'Missing {name}; install it and retry.')


def link_directory(target, source):
    try:
        target.symlink_to(source, target_is_directory=True)
    except OSError:
        if not WINDOWS:
            raise
        # Windows allows symlinks only in developer mode or as administrator. A junction needs neither.
        run('cmd', '/c', 'mklink', '/J', target, source, capture=True)


def skill_install(directory, source):
    target = directory / source.name
    if target.exists() or target.is_symlink():
        if target.resolve() != source.resolve():
            raise RuntimeError(f'Refusing to overwrite {target}; it is not a link to this lab.')
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        link_directory(target, source)
    return {'skill': str(target), 'scope': 'user'}


def adb_ready(adb, serial, attach=False):
    if attach:
        try:
            subprocess.run([adb, 'connect', serial], capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            return False
    state = subprocess.run([adb, '-s', serial, 'get-state'], capture_output=True, text=True, timeout=5)
    return not state.returncode and state.stdout.strip() == 'device'


# Windows retries refused connections for the whole timeout, so it needs more of them in flight.
def open_ports(host, ports, timeout=1.5, concurrency=4000 if WINDOWS else 800):
    async def probe(port, gate, found):
        async with gate:
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
                writer.close()
                found.append(port)
            except (OSError, asyncio.TimeoutError):
                pass

    async def scan():
        gate, found = asyncio.Semaphore(concurrency), []
        await asyncio.gather(*(probe(port, gate, found) for port in ports))
        return sorted(found)

    return asyncio.run(scan())


# Wireless debugging picks a new port after each reboot or toggle, and mDNS does not cross Tailscale.
ADB_PORTS = range(30000, 61000)
RESERVATION_HOURS = 2
MAX_RESERVATION_HOURS = 12


def reservation():
    """The live reservation, or None when there is none or it has expired. It names the device it holds."""
    path = STATE / 'session.json'
    if not path.exists():
        return None
    session = json.loads(path.read_text())
    return session if session.get('expires_at', 0) > time.time() else None


def hours(value):
    value = float(value)
    if not 0 < value <= MAX_RESERVATION_HOURS:
        raise argparse.ArgumentTypeError(f'choose between 0 and {MAX_RESERVATION_HOURS} hours')
    return value


def skill_parser(sub, example):
    p = command(sub, 'skill-install', 'Link the agent skill into a user skill directory.',
                example, example + ' --directory ~/.codex/skills')
    p.add_argument('--directory', type=expand, default=Path.home() / '.agents/skills', metavar='<path>', help='User skill directory; default: ~/.agents/skills.')


def make_parser(sandbox=None):
    import devices
    import emulator
    parser = Parser(prog='t3-android-lab', description='Give a T3 Code agent Android phones and emulators to test any app on.',
                    examples=('t3-android-lab device list', 't3-android-lab device connect lab-phone',
                              't3-android-lab device connect tablet --port 36000', 't3-android-lab emulator create cloud'),
                    epilog='Output:\n  Text on a terminal; one JSON object when piped or with --json.\n'
                           '  Agents and scripts that parse output should always pass --json.\n'
                           '  The last --json or --text flag wins, at any command level.\n'
                           '  Timer commands keep their JSON output.\n'
                           '  Errors go to stderr. Exit codes: 0 success, 1 failure, 2 usage error.\n\n'
                           'Run t3-android-lab <command> --help for options and examples.')
    sub = parser.add_subparsers(dest='action', required=True, metavar='<command>', title='commands')
    devices.parser(sub)
    emulator.parser(sub)
    skill_parser(sub, 't3-android-lab skill-install')
    if sandbox:
        sandbox.parser(sub)
    elif T3CODE.exists():
        command(sub, 'sandbox', 'Only for developing T3 Code itself. Not needed to test any other app.', 't3-android-lab sandbox --help')
    return parser


def load_sandbox():
    if str(T3CODE) not in sys.path:
        sys.path.append(str(T3CODE))
    import sandbox
    return sandbox


def dispatch(args, sandbox):
    import devices
    import emulator
    if args.action == 'skill-install':
        return skill_install(args.directory, ROOT / 'skills/t3-android-lab')
    if args.action == 'sandbox':
        return sandbox.dispatch(args)
    module, action, unlocked = ((devices, args.device_action, {'list', 'pair'}) if args.action == 'device'
                                else (emulator, args.emulator_action, {'list'}))
    if action in unlocked:
        return module.dispatch(args)
    with operation():
        return module.dispatch(args)


def main():
    for stream in [sys.stdout, sys.stderr]:
        stream.reconfigure(encoding='utf-8')
    first = next((arg for arg in sys.argv[1:] if not arg.startswith('-')), None)
    sandbox = load_sandbox() if first in SANDBOX_COMMANDS and T3CODE.exists() else None
    args = make_parser(sandbox).parse_args()
    if args.action in {'free', 'keep-alive'}:
        args.sandbox_action, args.action = args.action, 'sandbox'
    if sandbox:
        from report import render
    else:
        from text import render
    try:
        value = dispatch(args, sandbox)
        if value is not None:
            output(value, args, render)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, OperationBusy) and getattr(args, args.action + '_action', None) == 'keep-alive':
            output({'skipped': 'operation-in-progress'}, args, render)
            return
        print('Error: ' + str(error), file=sys.stderr)
        if isinstance(error, LabError):
            for hint in error.hints:
                print('  Try: ' + hint, file=sys.stderr)
        sys.exit(error.exit_code if isinstance(error, LabError) else 1)
