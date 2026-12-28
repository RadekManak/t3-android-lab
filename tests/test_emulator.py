from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import devices
import emulator
import lab


def ago(hours):
    moment = datetime.now(timezone.utc) - timedelta(hours=hours)
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class Heaven:
    """Stands in for hvn. Records calls and keeps one sandbox's state."""
    def __init__(self, state='stopped', snapshots=(), fail=None):
        self.state, self.snapshots, self.fail, self.calls = state, list(snapshots), fail, []

    def __call__(self, *args, capture=True):
        call = ' '.join(map(str, args))
        self.calls.append(call)
        if self.fail and self.fail in call:
            raise RuntimeError('hvn failed')
        if args[0] == 'create':
            self.state = 'running'
            return json.dumps({'sandbox': 'sb_1'})
        if args[0] in {'start', 'stop'}:
            self.state = {'start': 'running', 'stop': 'stopped'}[args[0]]
        if args[0] == 'snapshots':
            return json.dumps({'snapshots': [{'snapshot': s, 'state': 'ready'} for s in self.snapshots]})
        if args[0] == 'status':
            return json.dumps({'state': self.state, 'started_at': ago(1), 'stop_at': ago(-2),
                               'cost': {'per_hour_micros': 32400}})
        return ''

    def ran(self, text):
        return [call for call in self.calls if text in call]


class EmulatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for patcher in [patch.object(devices, 'CONFIG', self.root / 'devices.local.json'),
                        patch.multiple(lab, STATE=self.root / '.state',
                                       adb_executable=lambda value: '/sdk/adb', adb_ready=lambda *a, **k: True),
                        patch.multiple(emulator, open_tunnel=lambda *a: True, close_tunnel=lambda *a: None,
                                       ssh_config=lambda: Path('/ssh'), video_warning=dict),
                        patch.object(emulator.subprocess, 'run')]:
            patcher.start()
            self.addCleanup(patcher.stop)

    def heaven(self, **options):
        fake = Heaven(**options)
        patcher = patch.object(emulator, 'hvn', fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def register(self, name='cloud', host='127.0.5.1'):
        config = devices.load()
        config['devices'][name] = {'host': host, 'port': 5555, 'mode': 'on-demand', 'sandbox': 'sb_1'}
        lab.save_json(devices.CONFIG, config)

    def test_first_create_saves_its_setup_and_the_next_reuses_it(self):
        heaven = self.heaven()
        self.assertFalse(emulator.create(devices.load(), 'cloud', 2)['reused_setup'])
        self.assertTrue(heaven.ran('create medium nested'))
        saved = heaven.ran('snapshot sb_1')[0].split()[-1]
        heaven = self.heaven(snapshots=['someone-elses', saved])
        self.assertTrue(emulator.create(devices.load(), 'second', 2)['reused_setup'])
        self.assertTrue(heaven.ran(f'create --snapshot {saved}'))

    def test_every_run_has_an_end_time(self):
        heaven = self.heaven()
        emulator.create(devices.load(), 'cloud', 2)
        for call in heaven.ran('create ') + heaven.ran('start '):
            self.assertIn('--stop-after 7200s', call)

    def test_failed_create_keeps_an_entry_that_delete_can_remove(self):
        self.heaven(fail='guest.sh boot')
        with self.assertRaises(lab.LabError) as raised:
            emulator.create(devices.load(), 'cloud', 2)
        self.assertIn('t3-android-lab emulator delete cloud', raised.exception.hints)
        heaven = self.heaven(state='running')
        emulator.delete(devices.load(), 'cloud')
        self.assertTrue(heaven.ran('delete sb_1'))
        self.assertEqual(devices.load()['devices'], {})

    def test_stop_saves_android_first_and_keeps_running_when_the_save_fails(self):
        self.register()
        heaven = self.heaven(state='running')
        self.assertTrue(emulator.stop(devices.load(), 'cloud')['android_saved'])
        actions = [call for call in heaven.calls if 'guest.sh' in call or call.startswith('stop')]
        self.assertEqual([action.split()[-1] for action in actions], ['save', 'shutdown', 'sb_1'])
        heaven = self.heaven(state='running', fail='guest.sh save')
        with self.assertRaisesRegex(lab.LabError, 'still running and charged'):
            emulator.stop(devices.load(), 'cloud')
        self.assertEqual(heaven.state, 'running')

    def test_the_charge_stops_even_when_this_computer_or_the_guest_fails(self):
        self.register()
        heaven = self.heaven(state='running', fail='guest.sh')
        with patch.object(lab, 'adb_executable', side_effect=lab.LabError('no adb')):
            emulator.stop(devices.load(), 'cloud', discard=True)
        self.assertEqual(heaven.state, 'stopped')

    def test_a_failed_delete_keeps_the_entry(self):
        self.register()
        self.heaven(state='running', fail='delete sb_1')
        with self.assertRaises(RuntimeError):
            emulator.delete(devices.load(), 'cloud')
        self.assertIn('cloud', devices.load()['devices'])

    def test_a_reserved_emulator_can_run_longer_but_not_shorter(self):
        self.register()
        lab.save_json(lab.STATE / 'session.json', {'owner': 'thread', 'device': 'cloud', 'expires_at': 9e9})
        heaven = self.heaven(state='running')
        with self.assertRaisesRegex(lab.LabError, 'reserved by thread'):
            emulator.bring_up(devices.load(), 'cloud', 1)
        self.assertEqual(heaven.ran('update'), [])
        emulator.bring_up(devices.load(), 'cloud', 3)
        seconds = int(heaven.ran('update')[0].split()[-1][:-1])
        self.assertAlmostEqual(seconds, 4 * 3600, delta=5)

    def test_list_still_shows_the_others_when_one_sandbox_cannot_be_read(self):
        self.register()
        self.heaven(fail='status')
        self.assertEqual(emulator.inventory(devices.load())['emulators']['cloud']['state'], 'unknown')

    def test_connecting_never_starts_or_scans(self):
        self.register()
        heaven = self.heaven()
        with patch.object(lab, 'adb_ready', return_value=False), patch.object(lab, 'open_ports') as scan, \
             patch.object(emulator.time, 'sleep'):
            with self.assertRaises(lab.LabError) as raised:
                devices.connect(devices.load(), 'cloud', discover=True)
        self.assertIn('t3-android-lab emulator start cloud', raised.exception.hints)
        self.assertEqual(heaven.calls, [])
        scan.assert_not_called()

    def test_a_tunnel_that_cannot_open_fails_without_retries(self):
        self.register()
        with patch.object(emulator, 'open_tunnel', return_value=False) as opened, patch.object(lab, 'adb_ready') as ready:
            with self.assertRaisesRegex(lab.LabError, 'may be stopped'):
                devices.connect(devices.load(), 'cloud')
        opened.assert_called_once()
        ready.assert_not_called()

    def test_stop_and_delete_refuse_while_a_thread_has_it_reserved(self):
        self.register()
        lab.save_json(lab.STATE / 'session.json', {'owner': 'thread', 'device': 'cloud', 'expires_at': 9e9})
        heaven = self.heaven(state='running')
        for action in [emulator.stop, emulator.delete]:
            with self.assertRaisesRegex(lab.LabError, 'reserved by thread'):
                action(devices.load(), 'cloud')
        self.assertEqual(heaven.calls, [])

    def test_a_reservation_from_an_earlier_version_protects_every_emulator(self):
        self.register()
        lab.save_json(lab.STATE / 'session.json', {'owner': 'thread', 'expires_at': 9e9})
        heaven = self.heaven(state='running')
        with self.assertRaisesRegex(lab.LabError, 'reserved by thread'):
            emulator.delete(devices.load(), 'cloud')
        self.assertEqual(heaven.calls, [])

    def test_phones_are_not_emulators_and_emulators_are_not_plain_entries(self):
        self.register()
        devices.add('phone', '100.64.0.1', 'managed', 35000)
        self.heaven()
        with self.assertRaisesRegex(lab.LabError, 'not a Heaven emulator'):
            emulator.stop(devices.load(), 'phone')
        with self.assertRaisesRegex(lab.LabError, 'leave its sandbox behind'):
            devices.dispatch(lab.make_parser().parse_args(['device', 'remove', 'cloud']))


if __name__ == '__main__':
    unittest.main()
