"""Someone testing their own app must never meet the machinery for testing T3 Code itself."""
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import lab
from cli_fixture import CliCase

MACHINERY = re.compile(r'podman|quadlet|codex login|auth-file|vite\+|sandbox (?:setup|prepare|configure|install)|config\.local\.json', re.IGNORECASE)


class SplitTests(CliCase):
    parts = ['lib', 'bin', 't3code']

    def test_generic_code_skill_and_guides_do_not_mention_the_machinery(self):
        files = [path for pattern in ['lib/*.py', 'skills/*/*.md', 'docs/*.md', 'heaven/*'] for path in lab.ROOT.glob(pattern)]
        self.assertGreater(len(files), 8)
        for path in files:
            self.assertIsNone(MACHINERY.search(path.read_text(encoding='utf-8')), path)

    def test_generic_commands_do_not_load_t3code(self):
        for module in (self.root / 't3code/lib').glob('*.py'):
            module.write_text('raise SystemExit("t3code was loaded")')
        for args in [('--help',), ('device', 'list'), ('emulator', 'list'), ('device', 'keep-alive'), ('skill-install',)]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('t3code was loaded', self.cli('sandbox', 'status').stderr)

    def test_setup_installs_only_the_generic_skill(self):
        (self.root / 'skills/t3-android-lab').mkdir(parents=True)
        self.assertEqual(self.cli('skill-install').returncode, 0)
        self.assertEqual([path.name for path in (self.root / 'home/.agents/skills').iterdir()], ['t3-android-lab'])


if __name__ == '__main__':
    unittest.main()
