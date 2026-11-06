"""Interactive user flows with temporary sessions and scripted local model events."""

from contextlib import redirect_stdout
import io
import json
from unittest.mock import patch

from test_local_mentor import Fixture
from mentor_local import __main__ as cli
from mentor_local.storage import SessionStore


class InteractiveRuntime:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def start(self, **options):
        pass

    def model_present(self):
        return True

    def chat(self, messages, **options):
        self.calls.append((messages, options))
        answer = next(self.answers)
        yield {'message': {'content': answer}, 'done': True, 'done_reason': 'stop'}


class InteractiveChecks(Fixture):
    def run_cli(self, runtime, inputs):
        output = io.StringIO()
        with patch.object(cli, 'ROOT', self.root), patch.object(cli, 'LocalRuntime', return_value=runtime), \
             patch('sys.argv', ['mentor_local']), patch('builtins.input', side_effect=inputs), redirect_stdout(output):
            self.assertEqual(cli.main(), 0)
        return output.getvalue()

    def test_finish_saves_a_grounded_note_and_restart_does_not_repeat_the_lesson(self):
        attempt = 'Моя попытка: план подготовки отчёта к пятнице, список шагов.'
        note = {'topic': 'Цель и результат', 'user_attempt_quote': attempt, 'next_step': 'Повторить приём на новой задаче'}
        runtime = InteractiveRuntime(['Один пример. Теперь твоя попытка.', 'Цель и формат понятны.', json.dumps(note, ensure_ascii=False)])
        self.run_cli(runtime, [attempt, 'Закончили.', '/exit'])
        store = SessionStore(self.root / 'memory' / 'local')
        state = store.load()
        self.assertEqual(len(state['messages']), 6)
        self.assertEqual(state['checkpoint']['user_attempt_quote'], attempt)
        self.assertEqual(len(runtime.calls), 3)  # The closing reply no longer calls the model.
        self.assertEqual(state['messages'][-1]['response_source'], 'application')
        self.assertIn('Вернуться к последнему запросу', state['checkpoint']['next_step'])
        self.assertEqual((self.root / 'memory' / 'progress.md').read_text('utf-8'), 'Учебная синтетическая память.')
        resumed_runtime = InteractiveRuntime([])
        output = self.run_cli(resumed_runtime, ['/exit'])
        self.assertEqual(resumed_runtime.calls, [])
        self.assertIn(state['checkpoint']['next_step'], output)
        self.assertIn('В переписке есть твои попытки', output)
        self.assertIn(attempt, output)

    def test_a_length_limited_last_answer_is_marked_when_the_window_reopens(self):
        state = self.store.load()
        state['messages'] = [
            {'role': 'user', 'content': 'Объясни подробно'},
            {'role': 'assistant', 'content': 'Первая часть ответа', 'incomplete': True},
        ]
        self.store.save(state)
        output = self.run_cli(InteractiveRuntime([]), ['/exit'])
        self.assertIn('достиг предела длины', output)
        self.assertIn('Первая часть ответа', output)
