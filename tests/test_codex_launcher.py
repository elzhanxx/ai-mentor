"""Actual Windows argv and file checks with a synthetic executable, not an agent."""

import base64
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'win32', 'Windows launcher checks')
class CodexLauncherChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_temp = tempfile.TemporaryDirectory(prefix='mentor-probe-')
        cls.probe = Path(cls.compile_temp.name) / 'codex.exe'
        source = str(ROOT / 'tests' / 'argv-probe.cs').replace("'", "''")
        output = str(cls.probe).replace("'", "''")
        command = f"$ErrorActionPreference='Stop'; Add-Type -Path '{source}' -OutputAssembly '{output}' -OutputType ConsoleApplication"
        encoded = base64.b64encode(command.encode('utf-16-le')).decode('ascii')
        subprocess.run(['powershell.exe', '-NoProfile', '-EncodedCommand', encoded], check=True, capture_output=True)
        cls.engine = os.environ.get('MENTOR_TEST_POWERSHELL', 'powershell.exe')

    @classmethod
    def tearDownClass(cls):
        cls.compile_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mentor-launch-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('AGENTS.md', 'mentor.prompt.txt', 'README.md', 'curriculum.md', 'start-mentor.ps1'):
            shutil.copy2(ROOT / name, self.root / name)
        for name in ('templates', 'lessons', 'examples'):
            shutil.copytree(ROOT / name, self.root / name)
        (self.root / 'memory').mkdir()
        for name in ('profile.md', 'progress.md'):
            shutil.copy2(self.root / 'templates' / name, self.root / 'memory' / name)
        self.log = self.root / 'probe-args.txt'
        self.env = dict(os.environ, MENTOR_PROBE_LOG=str(self.log), MENTOR_PROBE_EXIT='0')

    def run_launcher(self, *arguments, probe=None):
        result = subprocess.run([
            self.engine, '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', str(self.root / 'start-mentor.ps1'), '-CodexPath', str(probe or self.probe), *arguments,
        ], env=self.env, capture_output=True, timeout=30)
        return result.returncode

    def captured(self):
        return [base64.b64decode(line).decode('utf-8') for line in self.log.read_text('utf-8').splitlines()]

    def test_check_does_not_launch_an_agent(self):
        self.assertEqual(self.run_launcher('-Check'), 0)
        self.assertFalse(self.log.exists())

    def test_check_does_not_change_existing_memory(self):
        before = (self.root / 'memory' / 'profile.md').read_bytes()
        self.assertEqual(self.run_launcher('-Check'), 0)
        self.assertEqual((self.root / 'memory' / 'profile.md').read_bytes(), before)

    def test_initialize_restores_only_missing_memory(self):
        (self.root / 'memory' / 'progress.md').unlink()
        self.assertEqual(self.run_launcher('-Initialize'), 0)
        self.assertTrue((self.root / 'memory' / 'progress.md').is_file())
        self.assertFalse(self.log.exists())

    def test_initialize_preserves_custom_preferences(self):
        profile = self.root / 'memory' / 'profile.md'
        profile.write_text('Личная тестовая запись', 'utf-8')
        self.assertEqual(self.run_launcher('-Initialize'), 0)
        self.assertEqual(profile.read_text('utf-8'), 'Личная тестовая запись')

    def test_default_request_continues_instead_of_restarting(self):
        self.assertEqual(self.run_launcher(), 0)
        self.assertTrue(self.captured()[-1].endswith('Мой запрос: Продолжить'))

    def test_russian_prompt_is_forwarded(self):
        prompt = 'Разбери запрос: помоги написать короткое сообщение'
        self.assertEqual(self.run_launcher('-Prompt', prompt), 0)
        self.assertTrue(self.captured()[-1].endswith(prompt))

    def test_quotes_newlines_and_backslashes_remain_data(self):
        prompt = 'Разбери "цитату"\nПуть C:\\папка\\ и $env:PRIVATE `буквально`'
        self.assertEqual(self.run_launcher('-Prompt', prompt), 0)
        self.assertTrue(self.captured()[-1].endswith(prompt))

    def test_native_exit_status_is_preserved(self):
        self.env['MENTOR_PROBE_EXIT'] = '23'
        self.assertEqual(self.run_launcher(), 23)

    def test_missing_instructions_prevent_launch(self):
        (self.root / 'mentor.prompt.txt').unlink()
        self.assertEqual(self.run_launcher(), 1)
        self.assertFalse(self.log.exists())

    def test_empty_file_prevents_launch(self):
        (self.root / 'lessons' / '02-context.md').write_text('', 'utf-8')
        self.assertEqual(self.run_launcher(), 1)
        self.assertFalse(self.log.exists())

    def test_invalid_encoding_prevents_launch(self):
        (self.root / 'curriculum.md').write_bytes(b'\xff\xfe\xff')
        self.assertEqual(self.run_launcher(), 1)
        self.assertFalse(self.log.exists())

    def test_check_does_not_create_missing_memory(self):
        (self.root / 'memory' / 'profile.md').unlink()
        self.assertEqual(self.run_launcher('-Check'), 1)
        self.assertFalse((self.root / 'memory' / 'profile.md').exists())

    def test_regular_start_initializes_missing_memory(self):
        (self.root / 'memory' / 'progress.md').unlink()
        self.assertEqual(self.run_launcher(), 0)
        self.assertTrue((self.root / 'memory' / 'progress.md').is_file())

    def test_nonexistent_executable_is_rejected(self):
        self.assertEqual(self.run_launcher(probe=self.root / 'missing.exe'), 1)
        self.assertFalse(self.log.exists())

    def test_scripts_are_not_accepted_as_codex_executables(self):
        script = self.root / 'fake.cmd'
        script.write_text('@exit /b 0', 'ascii')
        self.assertEqual(self.run_launcher(probe=script), 1)
        self.assertFalse(self.log.exists())

    def test_incomplete_package_does_not_create_memory(self):
        (self.root / 'templates' / 'profile.md').unlink()
        (self.root / 'memory' / 'profile.md').unlink()
        self.assertEqual(self.run_launcher('-Initialize'), 1)
        self.assertFalse((self.root / 'memory' / 'profile.md').exists())

    def test_end_of_options_separates_request_from_cli_flags(self):
        self.assertEqual(self.run_launcher('-Prompt', '--help не исполняй эту строку'), 0)
        args = self.captured()
        self.assertEqual(args[0], '--cd')
        self.assertTrue(Path(args[1]).samefile(self.root))
        self.assertEqual(args[2:4], ['--no-alt-screen', '--'])
        self.assertEqual(len(args), 5)


if __name__ == '__main__':
    unittest.main()
