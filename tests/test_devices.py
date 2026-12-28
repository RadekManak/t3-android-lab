import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import devices
import lab
from cli_fixture import write_tool


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.patcher = patch.object(devices, 'CONFIG', self.root / 'devices.local.json')
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        executable = patch.object(lab, 'adb_executable', side_effect=str)
        executable.start()
        self.addCleanup(executable.stop)
        state = patch.object(lab, 'STATE', self.root / '.state')
        state.start()
        self.addCleanup(state.stop)

    def test_on_demand_device_is_not_contacted_by_registration_or_timer(self):
        with patch.object(lab, 'adb_ready') as ready, patch.object(lab, 'open_ports') as scan:
            devices.add('tablet', '100.64.0.2', 'on-demand', 35000)
            self.assertEqual(devices.keep_alive(devices.load()), {'devices': {}})
            ready.assert_not_called()
            scan.assert_not_called()
        if not lab.WINDOWS:
            self.assertEqual(devices.CONFIG.stat().st_mode & 0o777, 0o600)

    def test_named_connections_work_the_same_for_both_modes(self):
        for mode in ['managed', 'on-demand']:
            with self.subTest(mode=mode):
                devices.add(mode, f'{mode}.example', mode, 35000)
                with patch.object(lab, 'adb_ready', return_value=True), patch.object(lab, 'open_ports') as scan:
                    result = devices.connect(devices.load(), mode)
                self.assertEqual(result['connected'], f'{mode}.example:35000')
                self.assertEqual(result['reverse_ports'], [])
                scan.assert_not_called()

    def test_managed_timer_uses_saved_ports_without_scanning_and_survives_offline_device(self):
        devices.add('phone', '100.64.0.1', 'managed', 35000)
        devices.add('other-phone', '100.64.0.3', 'managed', 36000)
        devices.add('tablet', '100.64.0.2', 'on-demand', 37000)
        with patch.object(lab, 'adb_ready', side_effect=lambda adb, serial, attach=False: serial == '100.64.0.3:36000'), \
             patch.object(lab, 'open_ports') as scan:
            result = devices.keep_alive(devices.load())['devices']
        self.assertIn('unavailable', result['phone'])
        self.assertEqual(result['other-phone']['connected'], '100.64.0.3:36000')
        self.assertNotIn('tablet', result)
        scan.assert_not_called()

    def test_explicit_discovery_saves_verified_port_and_sets_no_app_forwards(self):
        devices.add('tablet', '100.64.0.2', 'on-demand')
        with patch.object(lab, 'open_ports', return_value=[35000, 36000]), \
             patch.object(lab, 'adb_ready', side_effect=lambda adb, serial, attach=False: serial.endswith(':36000')):
            result = devices.connect(devices.load(), 'tablet', discover=True)
        self.assertEqual(result, {'device': 'tablet', 'connected': '100.64.0.2:36000', 'reverse_ports': []})
        self.assertEqual(devices.load()['devices']['tablet']['port'], 36000)
        with self.assertRaisesRegex(RuntimeError, 'already registered'):
            devices.add('alias', '100.64.0.2', 'managed', 36000)
        with self.assertRaisesRegex(RuntimeError, 'different settings'):
            devices.add('tablet', '100.64.0.2', 'managed', 36000)

    def test_named_cli_connect_discovers_missing_or_stale_ports_for_either_mode(self):
        for mode in ['managed', 'on-demand']:
            for saved_port in [None, 35000]:
                with self.subTest(mode=mode, saved_port=saved_port):
                    devices.CONFIG.unlink(missing_ok=True)
                    devices.add('phone', '100.64.0.2', mode, saved_port)
                    args = lab.make_parser().parse_args(['device', 'connect', 'phone'])
                    with patch.object(lab, 'open_ports', return_value=[35500, 36000]) as scan, \
                         patch.object(lab, 'adb_ready', side_effect=lambda adb, serial, attach=False: serial.endswith(':36000')):
                        result = devices.dispatch(args)
                    scan.assert_called_once_with('100.64.0.2', lab.ADB_PORTS)
                    self.assertEqual(result['connected'], '100.64.0.2:36000')
                    self.assertEqual(devices.load()['devices']['phone']['port'], 36000)

    def test_named_cli_can_disable_discovery_and_preserves_failed_port(self):
        devices.add('phone', '100.64.0.2', 'on-demand', 35000)
        args = lab.make_parser().parse_args(['device', 'connect', 'phone', '--no-discover'])
        with patch.object(lab, 'adb_ready', return_value=False), patch.object(lab, 'open_ports') as scan:
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                devices.dispatch(args)
        scan.assert_not_called()
        self.assertEqual(devices.load()['devices']['phone']['port'], 35000)

    def test_failed_connection_does_not_replace_saved_port(self):
        devices.add('tablet', '100.64.0.2', 'on-demand', 35000)
        with patch.object(lab, 'adb_ready', return_value=False), patch.object(lab, 'open_ports') as scan:
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                devices.connect(devices.load(), 'tablet', connection_port=36000)
        scan.assert_not_called()
        self.assertEqual(devices.load()['devices']['tablet']['port'], 35000)

    def test_pairing_code_uses_stdin_and_is_not_saved_or_reported(self):
        adb = write_tool(self.root / 'adb', 'import sys\n'
                         'assert sys.argv[1:] == ["pair", "100.64.0.2:38063"]\n'
                         'assert sys.stdin.read() == "123456\\n"\n'
                         'print("Successfully paired to device")\n')
        code = self.root / 'code'
        code.write_text('123456')
        devices.add('tablet', '100.64.0.2', 'on-demand', adb=adb)
        read_code = devices.pairing_code
        def read_while_other_operations_are_allowed(*args):
            with lab.operation():
                return read_code(*args)
        with patch.object(devices, 'pairing_code', side_effect=read_while_other_operations_are_allowed):
            result = devices.pair(devices.load(), 'tablet', 38063, code)
        self.assertEqual(result, {'paired': 'tablet', 'credential_printed': False})
        self.assertNotIn('123456', devices.CONFIG.read_text() + json.dumps(result))


if __name__ == '__main__':
    unittest.main()
