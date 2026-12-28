"""Run the real CLI from a copy of the lab, with no device or service access. Works on Linux and Windows."""
import errno
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

import lab


def write_tool(path, script):
    """An executable Python tool. Returns the file to run."""
    if lab.WINDOWS:
        path.with_suffix('.py').write_text(script)
        path = path.with_suffix('.cmd')
        path.write_text(f'@"{sys.executable}" "%~dp0{path.stem}.py" %*\n')
    else:
        path.write_text('#!' + sys.executable + '\n' + script)
        path.chmod(0o700)
    return path


class CliCase(unittest.TestCase):
    parts = ['lib', 'bin']

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        for part in self.parts:
            shutil.copytree(lab.ROOT / part, self.root / part, ignore=shutil.ignore_patterns('__pycache__'))
        self.command = [sys.executable, str(self.root / 'bin/t3-android-lab')]
        closed_server = socket.socket()
        closed_server.bind(('127.0.0.1', 0))
        self.addCleanup(closed_server.close)
        (self.root / 'home').mkdir()
        self.environment = {**os.environ, 'HOME': str(self.root / 'home'), 'USERPROFILE': str(self.root / 'home'),
                            'ADB_SERVER_SOCKET': f'tcp:127.0.0.1:{closed_server.getsockname()[1]}'}
        write_tool(self.root / 'bin/adb', 'from pathlib import Path\n'
                   f'Path({str(self.root / "adb-invoked")!r}).touch()\nraise SystemExit(1)\n')
        self.environment['PATH'] = str(self.root / 'bin') + os.pathsep + self.environment['PATH']

    def cli(self, *args, **kwargs):
        return subprocess.run([*self.command, *args], capture_output=True, text=True, timeout=30,
                              env=self.environment, **kwargs)

    def register(self):
        result = self.cli('device', 'add', 'tablet', '--host', '100.64.0.2')
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def tty(self, *args):
        import pty
        reader, writer = pty.openpty()
        try:
            process = subprocess.Popen([*self.command, *args], stdout=writer, stderr=subprocess.PIPE, env=self.environment)
            os.close(writer)
            writer = None
            output = b''
            while True:
                try:
                    chunk = os.read(reader, 4096)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                output += chunk
            _, errors = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, errors.decode())
            return output.decode().replace('\r\n', '\n')
        finally:
            os.close(reader)
            if writer is not None:
                os.close(writer)
