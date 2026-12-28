"""Exercise the sandbox commands with fake host tools."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / part) for part in ['lib', 't3code/lib', 'tests']]
import background
import lab
import sandbox
from cli_fixture import CliCase, write_tool
from report import render


class SandboxCliTests(CliCase):
    parts = ['lib', 'bin', 't3code']

    def test_unconfigured_and_incomplete_commands_explain_the_next_step(self):
        result = self.cli('sandbox', 'prepare')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Example:\n  t3-android-lab sandbox prepare', result.stderr)
        result = self.cli('sandbox', 'status')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Sandbox is not configured', result.stderr)
        self.assertIn('Try: t3-android-lab sandbox setup --checkout', result.stderr)

    def test_help_is_available_at_every_level_without_configuration(self):
        def visit(parser, path):
            result = self.cli(*path, '--help')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Examples:', result.stdout)
            self.assertIn('--json', result.stdout)
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for name, child in action.choices.items():
                        visit(child, [*path, name])
        visit(lab.make_parser(sandbox), [])
        self.assertFalse((self.root / 'config.local.json').exists())
        self.assertFalse((self.root / 'devices.local.json').exists())
        self.assertFalse((self.root / '.state').exists())

    def test_busy_timers_skip_successfully(self):
        (self.root / 'config.local.json').write_text('{}')
        (self.root / '.state').mkdir()
        for args in [('keep-alive',), ('sandbox', 'keep-alive')]:
            with (self.root / '.state/operation.lock').open('a') as lock:
                lab.lock(lock)
                self.assertEqual(json.loads(self.cli(*args, '--text').stdout), {'skipped': 'operation-in-progress'})
            self.assertEqual(json.loads(self.cli(*args).stdout), {'idle': True})

    def test_output_flags_are_not_saved_as_sandbox_configuration(self):
        checkout = self.root / 'checkout'
        checkout.mkdir()
        (checkout / 'package.json').write_text('{"name": "@t3tools/monorepo"}')
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
        result = self.cli('sandbox', 'configure', '--checkout', str(checkout), '--serial', '100.64.0.1:35000', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads((self.root / 'config.local.json').read_text())
        self.assertNotIn('output_format', config)
        self.assertEqual(config['serial'], '100.64.0.1:35000')

    def test_named_configuration_and_grouped_format_flags_do_not_contact_devices(self):
        self.register()
        checkout = self.root / 'checkout'
        checkout.mkdir()
        (checkout / 'package.json').write_text('{"name": "@t3tools/monorepo"}')
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
        result = self.cli('--text', 'sandbox', '--text', 'configure', '--checkout', str(checkout),
                          '--device', 'tablet', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['device'], 'tablet')
        config = json.loads((self.root / 'config.local.json').read_text())
        for key in ['serial', 'adb', 'output_format', 'action', 'sandbox_action']:
            self.assertNotIn(key, config)
        result = self.cli('sandbox', 'configure', '--metro-port', '8082', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.root / 'config.local.json').read_text())['metro_port'], 8082)
        invalid = self.cli('sandbox', 'configure', '--device', 'missing')
        self.assertEqual(invalid.returncode, 1)
        self.assertIn('Unknown device', invalid.stderr)
        self.assertFalse((self.root / 'adb-invoked').exists())

    def test_setup_cli_with_fake_host_tools_preserves_authentication_on_retry(self):
        self.register()
        checkout = self.root / 'checkout'
        checkout.mkdir()
        (checkout / 'package.json').write_text('{"name": "@t3tools/monorepo", "engines": {"node": "24.0.0"}}')
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
        (checkout / 'apps/server/node_modules/effect').mkdir(parents=True)
        (checkout / 'apps/server/package.json').write_text('{"dependencies": {}}')
        codex = self.root / 'codex'
        codex.write_bytes(b'\x7fELFfixture')
        (self.root / 't3code/lib/verify.py').write_text('print("PASS fixture isolation verifier")\n')
        fixture_auth = self.root / 'sandbox-auth.json'
        scripts = {
            'node': 'import sys\nif "--input-type=module" in sys.argv: print("{}")\n',
            'vp': '',
            'systemctl': '',
            'podman': 'import sys\nfrom pathlib import Path\n'
                      f'auth = Path({str(fixture_auth)!r})\n'
                      'if "-i" in sys.argv: auth.write_text(sys.stdin.read())\n'
                      'if any(arg.startswith("test -s") for arg in sys.argv):\n'
                      '    raise SystemExit(0 if auth.exists() else 1)\n',
        }
        for name, script in scripts.items():
            write_tool(self.root / 'bin' / name, script)
        auth = self.root / 'host-auth.json'
        auth.write_text('{"tokens": {"access_token": "fixture"}, "history": "excluded"}')
        result = self.cli('sandbox', 'setup', '--checkout', str(checkout), '--device', 'tablet',
                          '--codex-binary', str(codex), '--auth-file', str(auth), '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['authentication'], 'imported')
        self.assertIn('PASS fixture isolation verifier', result.stderr)
        fixture_auth.write_text('{"tokens": {"access_token": "refreshed"}}')
        result = self.cli('sandbox', 'setup', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['authentication'], 'preserved')
        self.assertEqual(json.loads(fixture_auth.read_text())['tokens']['access_token'], 'refreshed')
        self.assertFalse((self.root / 'adb-invoked').exists())
        self.assertNotIn('auth', (self.root / 'config.local.json').read_text())

    def test_removed_native_skip_flag_is_a_usage_error(self):
        result = self.cli('sandbox', 'prepare', '.', '--owner', 'thread-a', '--skip-native')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')

    def test_watch_and_timer_output_ignore_text_flags(self):
        (self.root / 'config.local.json').write_text('{}')
        for args in [('free',), ('free', '--text'), ('--text', 'free'),
                     ('sandbox', 'free'), ('sandbox', 'free', '--text')]:
            self.assertEqual(self.cli(*args).stdout, '{"free": true}\n')
        self.assertEqual(self.tty('free', '--text'), '{"free": true}\n')
        for args in [('keep-alive', '--text'), ('device', 'keep-alive', '--text'),
                     ('sandbox', 'keep-alive', '--text')]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            json.loads(result.stdout)
        session = {'owner': 'other', 'worktree': '/fixture', 'expires_at': 9999999999}
        (self.root / '.state/session.json').write_text(json.dumps(session))
        self.assertEqual(self.cli('free', '--text').stdout, '')


class PresentationTests(unittest.TestCase):
    def test_status_describes_saved_configuration(self):
        status = {'session': None, 'serial': '100.64.0.1:35000', 'metro_port': 8081,
                  'backend_port': 13775, 'container': 'running', 'services': {'metro': 'inactive'}}
        rendered = render('sandbox status', status)
        self.assertIn('not probed', rendered)
        self.assertIn('phone is free', rendered)
        self.assertIn('Next:', rendered)
        status['session'] = {'owner': 'thread-a', 'worktree': '/fixture', 'expires_at': 9999999999,
                             'expires_in_minutes': 42}
        rendered = render('sandbox status', status)
        self.assertIn('thread-a for /fixture', rendered)
        self.assertIn('42 min left', rendered)
        self.assertNotIn('Next:', rendered)

    def test_native_install_logs_go_to_stderr(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {'serial': '100.64.0.1:35000', 'adb': '/fixture/sdk/adb', 'metro_port': 8081, 'backend_port': 13775}
            with patch.object(Path, 'home', return_value=Path(temporary)), \
                 patch.object(background, 'systemctl'), \
                 patch.multiple(sandbox, validate_worktree=lambda *a: None, claim=lambda *a: None,
                                stop_metro=lambda: None, build=lambda *a: None, install=lambda *a: None,
                                register_demo_project=lambda: None, connect=lambda *a: None,
                                executable=lambda name: '/fixture/' + name), patch.object(lab, 'run') as run:
                (Path(temporary) / '.config/systemd/user').mkdir(parents=True)
                result = sandbox.prepare(Path('/fixture'), 'thread-a', config)
            self.assertEqual(result['owner'], 'thread-a')
            self.assertIn('mobile:install', run.call_args.args)
            self.assertIs(run.call_args.kwargs['stdout'], sys.stderr)
            self.assertTrue(run.call_args.kwargs['env']['PATH'].startswith('/fixture/sdk' + os.pathsep))


if __name__ == '__main__':
    unittest.main()
