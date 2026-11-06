"""Evaluation commands use synthetic fixtures and a stub, never local inference."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mentor_local.chat import Tutor as RealTutor


ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


evaluation = load_script("evaluate-local")
dialogues = load_script("evaluate-dialogues")


class StubRuntime:
    starts = 0

    def __init__(self, root):
        self.config = {"model": {"name": "synthetic:stub"}, "context_length": 512,
                       "response_tokens": 40, "temperature": 0, "runtime": {"version": "stub"}}

    def start(self):
        type(self).starts += 1

    def model_present(self):
        return True

    def json_request(self, path, **kwargs):
        if path == "/api/version":
            return {"version": "stub"}
        if path == "/api/tags":
            return {"models": [{"name": "synthetic:stub", "digest": "synthetic-identity"}]}
        raise AssertionError("Unexpected request: " + path)

    def chat(self, messages, **options):
        yield {"message": {"thinking": "hidden synthetic trace", "content": ""}}
        yield {"message": {"content": "Синтетический ответ для проверки отчёта."}}
        yield {"message": {"content": ""}, "done": True, "done_reason": "stop",
               "prompt_eval_count": 10, "eval_count": 5, "total_duration": 400000000,
               "load_duration": 100000000, "prompt_eval_duration": 100000000,
               "eval_duration": 200000000}


class StubTutor:
    checkpoint_count = 0

    def __init__(self, root, runtime, store):
        self.runtime = runtime
        self.state = {}

    def select_lesson(self, number):
        self.state["lesson"] = number

    def reply(self, text, emit, **kwargs):
        chunks = list(self.runtime.chat([{"role": "system", "content": "Synthetic instruction"},
                                        {"role": "user", "content": text}]))
        answer = "".join(item.get("message", {}).get("content", "") for item in chunks)
        emit(answer)
        return {"answer": answer}

    def checkpoint(self):
        type(self).checkpoint_count += 1
        raise AssertionError("Checkpoint should have been skipped")


class EvaluationHarnessChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mentor-harness-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("templates", "lessons", "memory", "tests", "scripts", "mentor_local"):
            (self.root / name).mkdir()
        for name in ("mentor.prompt.txt", "mentor.local.prompt.txt", "local-runtime.lock.json"):
            (self.root / name).write_text("{}", "utf-8")
        for name in ("profile.md", "progress.md"):
            (self.root / "templates" / name).write_text("Synthetic empty template", "utf-8")
            (self.root / "memory" / name).write_text("PRIVATE_TEST_MARKER_MUST_NOT_BE_READ", "utf-8")
        (self.root / "lessons" / "01-first-request.md").write_text("Synthetic lesson", "utf-8")
        (self.root / "tests" / "tutor-scenarios.json").write_text(json.dumps([
            {"id": "first", "lesson": 1, "prompt": "Синтетический запрос"},
            {"id": "second", "lesson": 1, "prompt": "Другой синтетический запрос"},
        ]), "utf-8")
        (self.root / "tests" / "teaching-dialogues.json").write_text(json.dumps([
            {"id": "first", "lesson": 1, "turns": ["Первый запрос", "Второй запрос"], "checkpoints": True},
            {"id": "second", "lesson": 1, "turns": ["Ещё один запрос"], "checkpoints": True},
        ]), "utf-8")
        StubRuntime.starts = 0
        StubTutor.checkpoint_count = 0
        for module in (evaluation, dialogues):
            for name, value in (("ROOT", self.root), ("LocalRuntime", StubRuntime), ("Tutor", StubTutor)):
                patcher = patch.object(module, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.output = self.root / "report.jsonl"

    def run_command(self, module, arguments):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return module.main(arguments)

    def records(self):
        return [json.loads(line) for line in self.output.read_text("utf-8").splitlines()]

    def test_unknown_and_empty_ids_fail_before_start(self):
        for module in (evaluation, dialogues):
            for selection in ("typo", "first,typo", " , "):
                with self.subTest(command=module.__name__, only=selection), self.assertRaises(SystemExit) as error:
                    self.run_command(module, ["--only", selection, "--output", str(self.output)])
                self.assertEqual(error.exception.code, 2)
        self.assertEqual(StubRuntime.starts, 0)
        self.assertFalse(self.output.exists())

    def test_existing_report_is_preserved_and_model_is_not_started(self):
        self.output.write_text("existing evidence", "utf-8")
        for module in (evaluation, dialogues):
            with self.assertRaises(FileExistsError):
                self.run_command(module, ["--output", str(self.output)])
            self.assertEqual(self.output.read_text("utf-8"), "existing evidence")
        self.assertEqual(StubRuntime.starts, 0)

    def test_invalid_numeric_limits_fail_before_start(self):
        for option, value in (("--max-cases", "0"), ("--response-tokens", "-1"),
                              ("--context-length", "0"), ("--temperature", "nan"),
                              ("--presence-penalty", "3")):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                self.run_command(evaluation, [option, value])
        self.assertEqual(StubRuntime.starts, 0)

    def test_limited_scenario_run_has_identity_lengths_and_latency_without_private_memory(self):
        self.run_command(evaluation, ["--max-cases", "1", "--response-tokens", "24", "--output", str(self.output)])
        manifest, result, summary = self.records()
        self.assertEqual(manifest["selected_ids"], ["first"])
        self.assertEqual(manifest["runtime_parameters"]["response_tokens"], 24)

        self.assertEqual(manifest["model_identity"]["digest"], "synthetic-identity")
        self.assertTrue(all(len(item["sha256"]) == 64 for item in manifest["sources"]))
        self.assertEqual(result["response_source"], "model")
        self.assertEqual(result["model_totals"]["request_count"], 1)
        self.assertEqual(result["model_totals"]["prompt_eval_count"], 10)
        self.assertGreater(result["model_calls"][0]["system_characters"], 0)
        self.assertGreater(result["answer_characters"], 0)
        self.assertIsNotNone(result["first_model_thinking_seconds"])
        self.assertIsNotNone(result["first_visible_text_seconds"])
        self.assertLessEqual(result["first_model_thinking_seconds"], result["first_visible_text_seconds"])
        self.assertEqual(result["quality_review"]["status"], "pending_manual_review")
        self.assertEqual(summary["completed_operations"], 1)
        report = self.output.read_text("utf-8")
        self.assertNotIn("PRIVATE_TEST_MARKER_MUST_NOT_BE_READ", report)
        self.assertNotIn("hidden synthetic trace", report)
        self.assertEqual((self.root / "memory" / "progress.md").read_text("utf-8"), "PRIVATE_TEST_MARKER_MUST_NOT_BE_READ")

    def test_thinking_experiment_is_forwarded_to_the_model_call_and_recorded(self):
        self.run_command(evaluation, ['--max-cases', '1', '--thinking', 'on', '--output', str(self.output)])
        manifest, result, summary = self.records()
        self.assertIs(manifest['runtime_parameters']['evaluation_thinking_override'], True)
        self.assertIs(result['model_calls'][0]['options']['think'], True)

    def test_dialogue_limits_and_checkpoint_skip_bound_inference_calls(self):
        self.run_command(dialogues, ["--max-cases", "1", "--max-turns", "1", "--skip-checkpoints", "--output", str(self.output)])
        manifest, result, summary = self.records()
        self.assertEqual(manifest["selected_ids"], ["first"])
        self.assertEqual(result["record_type"], "turn")
        self.assertEqual(result["turn"], 1)
        self.assertEqual(summary["completed_operations"], 1)
        self.assertEqual(StubTutor.checkpoint_count, 0)

    def test_resume_after_checkpoint_reopens_saved_history_and_is_opt_in(self):
        for resume in (False, True):
            with self.subTest(resume=resume):
                observed_states = []
                model_calls = []

                class ObservedTutor(RealTutor):
                    def __init__(self, root, runtime, store):
                        super().__init__(root, runtime, store)
                        observed_states.append(json.loads(json.dumps(self.state)))

                class ContinuityRuntime(StubRuntime):
                    def chat(self, messages, **options):
                        model_calls.append(json.loads(json.dumps(messages)))
                        if 'format' in options:
                            note = {'topic': 'Синтетическая тема', 'user_attempt_quote': '',
                                    'next_step': 'Уточнить результат синтетической задачи'}
                            yield {'message': {'content': json.dumps(note, ensure_ascii=False)},
                                   'done': True, 'done_reason': 'stop', 'eval_count': 4,
                                   'prompt_eval_count': 12, 'eval_duration': 100000000}
                        else:
                            yield from super().chat(messages, **options)

                self.output = self.root / f'continuity-{resume}.jsonl'
                arguments = ['--only', 'first', '--max-turns', '1', '--output', str(self.output)]
                if resume:
                    arguments.append('--resume-after-checkpoint')
                with patch.object(dialogues, 'Tutor', ObservedTutor), patch.object(dialogues, 'LocalRuntime', ContinuityRuntime):
                    self.run_command(dialogues, arguments)
                records = self.records()
                self.assertEqual(len(observed_states), 2)
                self.assertEqual(observed_states[0]['messages'], [])
                self.assertEqual(len(observed_states[1]['messages']), 2)
                self.assertEqual(observed_states[1]['messages'][0]['content'], 'Первый запрос')
                self.assertEqual(observed_states[1]['checkpoint']['next_step'], 'Уточнить результат синтетической задачи')
                checkpoint = next(item for item in records if item['record_type'] == 'checkpoint')
                self.assertTrue(checkpoint['persisted_after_restart'])
                continued = [item for item in records if item.get('phase') == 'after_restart']
                self.assertEqual(len(continued), int(resume))
                self.assertEqual(len(model_calls), 3 if resume else 2)
                if resume:
                    result = continued[0]
                    self.assertEqual(result['record_type'], 'turn')
                    self.assertEqual(result['turn'], 2)
                    self.assertIn('Продолжить.', result['prompt'])
                    self.assertNotIn('error', result)
                    self.assertIn('Уточнить результат синтетической задачи', model_calls[-1][0]['content'])
                    self.assertEqual(model_calls[-1][1]['content'], 'Первый запрос')
                    self.assertEqual(model_calls[-1][-1]['content'], result['prompt'])
                    self.assertEqual(result['model_totals']['request_count'], 1)

    def test_resume_and_skip_checkpoints_conflict_before_start(self):
        with self.assertRaises(SystemExit) as error:
            self.run_command(dialogues, ['--resume-after-checkpoint', '--skip-checkpoints'])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(StubRuntime.starts, 0)

    def test_measurements_sum_all_tool_rounds_and_keep_visible_latency_separate(self):
        runtime = evaluation.MeasuredRuntime(StubRuntime(self.root))

        def operation(emit):
            for _ in range(2):
                list(runtime.chat([{"role": "user", "content": "test"}]))
            emit("Visible after tool rounds")
            return {"answer": "Visible after tool rounds"}

        result = evaluation.measure_operation(runtime, operation)
        self.assertEqual(result["model_totals"]["request_count"], 2)
        self.assertEqual(result["model_totals"]["prompt_eval_count"], 20)
        self.assertEqual(result["model_totals"]["eval_count"], 10)
        self.assertEqual(result["model_totals"]["load_duration"], 200000000)
        self.assertEqual(result["model_totals"]["eval_duration"], 400000000)
        self.assertEqual(result["model_calls"][0]["generation_tokens_per_second"], 25)
        self.assertLessEqual(result["first_model_content_seconds"], result["first_visible_text_seconds"])

    def test_application_answers_have_no_model_token_latency(self):
        runtime = evaluation.MeasuredRuntime(StubRuntime(self.root))

        def operation(emit):
            emit("Application text")
            return {"answer": "Application text", "response_source": "application"}

        result = evaluation.measure_operation(runtime, operation)
        self.assertEqual(result["response_source"], "application")
        self.assertEqual(result["model_totals"]["request_count"], 0)
        self.assertIsNone(result["first_model_content_seconds"])
        self.assertIsNone(result["model_totals"]["eval_count"])
        self.assertIsNotNone(result["first_visible_text_seconds"])

    def test_interrupted_operation_retains_metrics_without_a_fake_answer(self):
        runtime = evaluation.MeasuredRuntime(StubRuntime(self.root))

        def operation(emit):
            list(runtime.chat([{"role": "user", "content": "test"}]))
            raise RuntimeError("synthetic interruption")

        result = evaluation.measure_operation(runtime, operation)
        self.assertIn("synthetic interruption", result["error"])
        self.assertNotIn("answer", result)
        self.assertEqual(result["flags"], ["runtime_error"])
        self.assertEqual(result["model_totals"]["request_count"], 1)
        self.assertIsNone(result["first_visible_text_seconds"])


if __name__ == "__main__":
    unittest.main()
