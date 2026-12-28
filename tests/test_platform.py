"""The parts that differ between Linux and Windows."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import background
import lab

# Puts this process in a job that forbids breakaway and ends its processes when it closes.
CLOSING_JOB = '''
import ctypes, struct
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
limits = bytearray(144)
struct.pack_into('<I', limits, 16, 0x2000)
assert kernel.SetInformationJobObject(job, 9, bytes(limits), len(limits)), ctypes.get_last_error()
assert kernel.AssignProcessToJobObject(job, ctypes.c_void_p(kernel.GetCurrentProcess())), ctypes.get_last_error()
'''


class PlatformTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_only_one_operation_runs_at_a_time(self):
        with patch.object(lab, 'STATE', self.root):
            with lab.operation():
                with self.assertRaises(lab.OperationBusy):
                    with lab.operation():
                        self.fail('Two operations ran together')
            with lab.operation():
                pass

    def test_skill_install_is_idempotent_and_preserves_other_skills(self):
        source, directory = self.root / 'lab/my-skill', self.root / 'user-skills'
        source.mkdir(parents=True)
        for _ in range(2):
            lab.skill_install(directory, source)
        self.assertEqual((directory / 'my-skill').resolve(), source)
        other = self.root / 'other'
        (other / 'my-skill').mkdir(parents=True)
        (other / 'my-skill/SKILL.md').write_text('Existing skill')
        with self.assertRaisesRegex(RuntimeError, 'overwrite'):
            lab.skill_install(other, source)
        self.assertEqual((other / 'my-skill/SKILL.md').read_text(), 'Existing skill')

    @unittest.skipUnless(lab.WINDOWS, 'Windows only')
    def test_skill_install_needs_no_symlink_privilege(self):
        source = self.root / 'my-skill'
        source.mkdir()
        with patch.object(Path, 'symlink_to', side_effect=OSError('A required privilege is not held by the client')):
            for _ in range(2):
                lab.skill_install(self.root / 'user-skills', source)
        self.assertEqual((self.root / 'user-skills/my-skill').resolve(), source)

    @unittest.skipUnless(lab.WINDOWS, 'Windows only')
    def test_windows_launcher_passes_arguments_and_exit_codes(self):
        launcher = str(lab.ROOT / 'bin/t3-android-lab.cmd')
        for args, code in [(['--help'], 0), (['device', 'connect'], 2), (['device', 'connect', 'no such device'], 1)]:
            result = subprocess.run([launcher, *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stderr)
        self.assertIn("'no such device'", result.stderr)

    @unittest.skipUnless(lab.WINDOWS, 'Windows only')
    def test_tunnel_outlives_its_command_and_spares_other_ssh_sessions(self):
        def alive():
            return background.powershell("@(Get-CimInstance Win32_Process -Filter \"Name = 'ssh.exe'\" | "
                                         "Where-Object { $_.CommandLine -like '*sb_labtest*' }).Count")
        # A proxy that never answers keeps ssh alive without any network.
        proxy = f'ProxyCommand="{sys.executable}" -c "import time; time.sleep(60)" sb_labtest'
        ssh = [lab.executable('ssh'), '-F', 'NUL', '-o', proxy]
        tunnel = [*ssh, '-N', '-L', '127.77.1.2:5555:127.0.0.1:5555', 'sb_labtest.hvn']
        start = f'import background; background.start_tunnel("sb_labtest", {tunnel!r})'
        session = subprocess.Popen([*ssh, 'sb_labtest.hvn'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(session.wait)
        self.addCleanup(session.kill)
        for name, code in [('ordinary', start), ('job that ends its children', CLOSING_JOB + start)]:
            with self.subTest(name):
                subprocess.run([sys.executable, '-c', code], cwd=lab.ROOT / 'lib', check=True)
                try:
                    self.assertEqual(alive(), '2')
                finally:
                    background.stop_tunnel('sb_labtest')
                self.assertEqual(alive(), '1')
        self.assertIsNone(session.poll())

    @unittest.skipUnless(lab.WINDOWS, 'Windows only')
    def test_state_folder_has_the_permissions_of_an_ordinary_folder(self):
        def permissions(folder):
            listing = subprocess.run(['icacls', str(folder)], capture_output=True, text=True, check=True).stdout
            return listing.replace(str(folder), '').split()
        ordinary = self.root / 'ordinary'
        ordinary.mkdir()
        with patch.object(lab, 'STATE', self.root / 'state'):
            with lab.operation():
                pass
            self.assertEqual(permissions(lab.STATE), permissions(ordinary))

    def test_windows_timer_is_hidden_and_runs_the_generic_command(self):
        with patch.object(lab, 'STATE', self.root), patch.object(lab, 'WINDOWS', True), patch.object(background, 'powershell') as powershell:
            background.install_timer()
        script = powershell.call_args.args[0]
        self.assertIn('conhost.exe -Argument', script)
        self.assertIn('device keep-alive', script)


if __name__ == '__main__':
    unittest.main()
