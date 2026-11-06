"""Installer recovery checks use tiny local bytes, never a downloaded runtime."""

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from mentor_local.runtime import LocalRuntime, RuntimeFailure


class InstallRecoveryChecks(unittest.TestCase):
    def test_bad_cached_archive_is_kept_as_evidence_and_next_attempt_can_recover(self):
        with tempfile.TemporaryDirectory(prefix='mentor-install-test-') as directory:
            root = Path(directory)
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as archive:
                archive.writestr('ollama.exe', b'synthetic test executable, never run')
            valid_archive = data.getvalue()
            (root / 'local-runtime.lock.json').write_text(json.dumps({
                'port': 11439,
                'runtime': {
                    'version': 'test',
                    'url': 'https://invalid.example/synthetic.zip',
                    'sha256': hashlib.sha256(valid_archive).hexdigest(),
                    'size': len(valid_archive),
                },
            }), 'utf-8')
            runtime = LocalRuntime(root)
            downloads = runtime.home / 'downloads'
            downloads.mkdir(parents=True)
            cached = downloads / 'ollama-test-windows-amd64.zip'
            bad_bytes = b'damaged archive'
            cached.write_bytes(bad_bytes)
            with patch('mentor_local.runtime.urllib.request.urlopen') as download:
                with self.assertRaisesRegex(RuntimeFailure, 'заново'):
                    runtime.install(lambda _: None)
                download.assert_not_called()
            self.assertFalse(cached.exists())
            evidence = list(downloads.glob('*.invalid-*'))
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0].read_bytes(), bad_bytes)
            self.assertFalse(runtime.executable.exists())

            response = io.BytesIO(valid_archive)
            response.status = 200
            with patch('mentor_local.runtime.urllib.request.urlopen', return_value=response) as download:
                runtime.install(lambda _: None)
                download.assert_called_once()
            self.assertEqual(runtime.executable.read_bytes(), b'synthetic test executable, never run')
            self.assertEqual(evidence[0].read_bytes(), bad_bytes)


if __name__ == '__main__':
    unittest.main()
