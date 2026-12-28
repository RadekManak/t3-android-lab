"""Exercise the generic commands in a copy of the lab that has no t3code directory."""
import argparse
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import lab
from cli_fixture import CliCase, write_tool
from text import render


class CliTests(CliCase):
    def test_piped_output_preserves_json_and_flags_work_at_every_level(self):
        added = self.register()
        expected = {'added': 'tablet', 'host': '100.64.0.2', 'port': None, 'mode': 'on-demand', 'contacted': False}
        self.assertEqual(added.stdout, json.dumps(expected, ensure_ascii=False) + '\n')
        inventory = json.loads((self.root / 'devices.local.json').read_text())
        inventory['devices']['tablet']['connection'] = {'state': 'disconnected', 'serial': None}
        inventory.update(adb_found=True, adb_source='saved', adb_server={'state': 'not-running'})
        for args in [('device', 'list'), ('--json', 'device', 'list'),
                     ('device', '--json', 'list'), ('device', 'list', '--json'),
                     ('--text', 'device', 'list', '--json')]:
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, json.dumps(inventory, ensure_ascii=False) + '\n')
        for args in [('--text', 'device', 'list'), ('device', '--text', 'list'),
                     ('device', 'list', '--text'), ('--json', 'device', 'list', '--text')]:
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('SAVED PORT', result.stdout)
                self.assertIn('port not saved', result.stdout)
                self.assertIn('devices not contacted', result.stdout)
                self.assertIn('disconnected', result.stdout)
                self.assertNotIn('explicit user request', result.stdout)
        self.assertFalse((self.root / 'adb-invoked').exists())

    @unittest.skipIf(lab.WINDOWS, 'needs a pseudo-terminal')
    def test_terminal_defaults_to_text_and_json_can_override_it(self):
        self.register()
        self.assertIn('SAVED PORT', self.tty('device', 'list'))
        result = json.loads(self.tty('device', 'list', '--json'))
        self.assertEqual(result['devices']['tablet']['mode'], 'on-demand')

    def test_usage_and_runtime_errors_are_actionable_without_stdout(self):
        for args in [('device', 'connect'), ('emulator', 'stop')]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')
            self.assertIn('Example:\n  t3-android-lab', result.stderr)
            self.assertIn('--help', result.stderr)
        self.register()
        for args, message, hint in [
            (('device', 'connect', 'missing'), 'Unknown device', 't3-android-lab device list'),
            (('emulator', 'stop', 'tablet'), 'tablet is not a Heaven emulator', 't3-android-lab emulator list')]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, '')
            self.assertIn('Error: ' + message, result.stderr)
            self.assertIn('Try: ' + hint, result.stderr)
        self.assertIn('Registered: tablet', self.cli('device', 'connect', 'missing').stderr)

    def test_pairing_without_terminal_requires_file_and_requested_flag_is_removed(self):
        self.register()
        result = self.cli('device', 'pair', 'tablet', '--pairing-port', '38063')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertIn('--code-file', result.stderr)
        self.assertFalse((self.root / 'adb-invoked').exists())
        result = self.cli('device', 'connect', 'tablet', '--requested')
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / 'adb-invoked').exists())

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
        with patch.object(lab, 'T3CODE', self.root / 't3code/lib'):
            parser = lab.make_parser()
        visit(parser, [])
        self.assertFalse((self.root / 'config.local.json').exists())
        self.assertFalse((self.root / 'devices.local.json').exists())
        self.assertFalse((self.root / '.state').exists())

    def test_busy_timers_skip_successfully_and_retry_after_the_lock_is_released(self):
        self.register()
        inventory = (self.root / 'devices.local.json').read_bytes()
        with (self.root / '.state/operation.lock').open('a') as lock:
            lab.lock(lock)
            result = self.cli('device', 'keep-alive', '--text')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'skipped': 'operation-in-progress'})
            self.assertEqual(result.stderr, '')
        self.assertEqual((self.root / 'devices.local.json').read_bytes(), inventory)
        self.assertFalse((self.root / 'adb-invoked').exists())
        self.assertNotIn('skipped', json.loads(self.cli('device', 'keep-alive').stdout))

    def test_inventory_can_be_read_under_lock_but_mutations_cannot(self):
        self.register()
        with (self.root / '.state/operation.lock').open('a') as lock:
            lab.lock(lock)
            self.assertEqual(self.cli('device', 'list').returncode, 0)
            result = self.cli('device', 'remove', 'tablet')
            self.assertEqual(result.returncode, 1)
            self.assertIn('Another lab operation', result.stderr)
        self.assertIn('tablet', json.loads(self.cli('device', 'list').stdout)['devices'])

    def test_removal_is_idempotent_and_text_explains_it(self):
        self.register()
        self.assertEqual(json.loads(self.cli('device', 'remove', 'tablet').stdout), {'removed': 'tablet'})
        self.assertEqual(json.loads(self.cli('device', 'remove', 'tablet').stdout),
                         {'removed': 'tablet', 'already_removed': True})
        self.assertIn('Nothing to remove', self.cli('device', 'remove', 'tablet', '--text').stdout)

    def test_pairing_accepts_stdin_without_echoing_credentials(self):
        adb = write_tool(self.root / 'adb', 'import sys\n'
                         'assert sys.argv[1:] == ["pair", "100.64.0.2:38063"]\n'
                         'assert sys.stdin.read() == "123456\\n"\nprint("Successfully paired")\n')
        self.cli('device', 'add', 'tablet', '--host', '100.64.0.2', '--adb', str(adb))
        for path in ['-', '/dev/stdin']:
            result = self.cli('device', 'pair', 'tablet', '--pairing-port', '38063',
                              '--code-file', path, input='123456\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['paired'], 'tablet')
            self.assertNotIn('123456', result.stdout + result.stderr + (self.root / 'devices.local.json').read_text())


class PresentationTests(unittest.TestCase):
    def test_empty_inventory_explains_the_next_step(self):
        empty = render('device list', {'devices': {}, 'adb': None, 'adb_source': 'missing',
                                      'adb_found': False, 'adb_server': {'state': 'not-running'}})
        self.assertIn('No devices registered', empty)
        self.assertIn('device add', empty)


if __name__ == '__main__':
    unittest.main()
