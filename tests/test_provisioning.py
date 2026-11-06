from pathlib import Path
import runpy
import unittest


ROOT = Path(__file__).resolve().parents[1]
ensure_model = runpy.run_path(str(ROOT / 'scripts' / 'install-local.py'))['ensure_model']


class FakeRuntime:
    def __init__(self, present=()):
        self.config = {'model': {'name': 'ai-mentor-qwen35:4b-text', 'base_model': 'qwen3.5:4b', 'base_weights_sha256': 'sha256:expected'}}
        self.present = set(present)
        self.downloaded = []

    def model_present(self):
        return self.config['model']['name'] in self.present

    def pull_model(self):
        name = self.config['model']['name']
        self.downloaded.append(name)
        self.present.add(name)


class ProvisioningChecks(unittest.TestCase):
    def test_text_variant_is_built_from_a_downloadable_base_not_pulled_as_a_public_model(self):
        runtime = FakeRuntime()
        requested = []
        def builder(base, **options):
            requested.append((base, options))
            runtime.present.add('ai-mentor-qwen35:4b-text')
            return 'ai-mentor-qwen35:4b-text'
        ensure_model(runtime, builder)
        self.assertEqual(runtime.downloaded, ['qwen3.5:4b'])
        self.assertEqual(requested, [('qwen3.5:4b', {'expected_digest': 'sha256:expected'})])
        self.assertEqual(runtime.config['model']['name'], 'ai-mentor-qwen35:4b-text')

    def test_existing_text_model_does_not_download_or_rebuild(self):
        runtime = FakeRuntime(['ai-mentor-qwen35:4b-text'])
        ensure_model(runtime, lambda *args, **kwargs: self.fail('Unexpected rebuild'))
        self.assertEqual(runtime.downloaded, [])

    def test_a_failed_base_download_restores_the_selected_model(self):
        runtime = FakeRuntime()
        def fail_download():
            raise OSError('Synthetic network failure')
        runtime.pull_model = fail_download
        with self.assertRaises(OSError):
            ensure_model(runtime, lambda *args, **kwargs: None)
        self.assertEqual(runtime.config['model']['name'], 'ai-mentor-qwen35:4b-text')


if __name__ == '__main__':
    unittest.main()
