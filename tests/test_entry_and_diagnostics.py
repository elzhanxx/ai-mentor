"""Bootstrap and diagnostic checks use only synthetic data and fake runtime state."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, PROJECT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


entry = load_script("mentor_entry", "local-entry.py")
doctor = load_script("mentor_doctor", "check-local.py")


class EntryChecks(unittest.TestCase):
    def test_old_python_gets_actionable_error_without_loading_application(self):
        error = io.StringIO()
        with patch.object(entry.sys, "version_info", (3, 10)), patch.object(entry.runpy, "run_module") as run, redirect_stderr(error):
            self.assertEqual(entry.main(["start"]), 2)
        run.assert_not_called()
        self.assertIn("Python 3.11", error.getvalue())

    def test_prompt_is_passed_literally_and_original_argv_is_restored(self):
        prompt = 'Разбери "запрос"; $(echo text)\nC:\\урок\\'
        seen = []
        original = sys.argv
        original_path = list(sys.path)
        with patch.object(entry.runpy, "run_module", side_effect=lambda *a, **k: seen.append(list(sys.argv))):
            self.assertEqual(entry.main(["start", "--ask", prompt]), 0)
        self.assertEqual(seen, [["mentor_local", "--ask", prompt]])
        self.assertIs(sys.argv, original)
        self.assertEqual(sys.path, original_path)

    def test_check_dispatch_never_calls_installation(self):
        with patch.object(entry.runpy, "run_path") as run:
            self.assertEqual(entry.main(["check", "--json"]), 0)
        self.assertTrue(str(run.call_args.args[0]).endswith("check-local.py"))

    def test_interrupted_setup_has_clear_message_and_exit_code(self):
        error = io.StringIO()
        with patch.object(entry.runpy, "run_path", side_effect=KeyboardInterrupt), redirect_stderr(error):
            self.assertEqual(entry.main(["setup"]), 130)
        self.assertIn("Остановлено", error.getvalue())


class FakeRuntime:
    def __init__(self, **changes):
        self.state = {"runtime_installed": True, "server_running": True, "server_compatible": True,
                      "model_present": True, "ready": True, "model": "synthetic:tiny", "cloud_fallback": False}
        self.state.update(changes)

    def diagnostics(self):
        return dict(self.state)


class DiagnosticChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="mentor-doctor-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        names = ["mentor.prompt.txt", "local-runtime.lock.json", "templates/profile.md", "templates/progress.md"]
        names.extend("lessons/" + filename for _, filename in doctor.LESSONS.values())
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}" if name.endswith(".json") else "Синтетический материал", "utf-8")

    def test_ready_requires_both_materials_and_model_without_creating_memory(self):
        result = doctor.diagnose(self.root, FakeRuntime())
        self.assertTrue(result["ready"])
        self.assertIn("START_LOCAL.cmd", result["next_action"])
        self.assertFalse((self.root / "memory").exists())

    def test_missing_model_recommends_setup(self):
        result = doctor.diagnose(self.root, FakeRuntime(ready=False, model_present=False))
        self.assertFalse(result["ready"])
        self.assertIn("SETUP_LOCAL.cmd", result["next_action"])

    def test_stopped_server_is_not_mistaken_for_missing_installation(self):
        result = doctor.diagnose(self.root, FakeRuntime(ready=False, server_running=False, server_compatible=False, model_present=False))
        self.assertIn("START_LOCAL.cmd", result["next_action"])
        self.assertFalse(result["ready"])

    def test_incompatible_server_does_not_recommend_blind_restart(self):
        result = doctor.diagnose(self.root, FakeRuntime(ready=False, server_compatible=False))
        self.assertIn("несовместимый", result["next_action"])

    def test_missing_lesson_blocks_ready_and_names_file(self):
        (self.root / "lessons" / "06-tools.md").unlink()
        result = doctor.diagnose(self.root, FakeRuntime())
        self.assertFalse(result["ready"])
        self.assertIn("lessons/06-tools.md", result["missing_files"])
        self.assertIn("06-tools.md", doctor.format_report(result))

    def test_bad_utf8_is_reported_without_changes(self):
        path = self.root / "mentor.prompt.txt"
        path.write_bytes(b"\xc3\x28")
        result = doctor.diagnose(self.root, FakeRuntime())
        self.assertEqual(result["invalid_files"], ["mentor.prompt.txt"])
        self.assertEqual(path.read_bytes(), b"\xc3\x28")

    def test_invalid_configuration_has_restore_instruction_without_traceback(self):
        result = doctor.diagnose(self.root)
        self.assertFalse(result["ready"])
        self.assertFalse(result["configuration_ok"])
        self.assertIn("local-runtime.lock.json", result["next_action"])


if __name__ == "__main__":
    unittest.main()
