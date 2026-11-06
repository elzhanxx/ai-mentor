import copy
import unittest

from test_local_mentor import Fixture
from mentor_local.chat import Tutor
from mentor_local.runtime import RuntimeFailure


class ScriptedRuntime:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def chat(self, messages, **options):
        index = len(self.calls)
        self.calls.append((copy.deepcopy(messages), options))
        for event in self.responses[index]:
            if isinstance(event, Exception):
                raise event
            yield event


def call_event(name='calculator', expression='1200+800+600'):
    return {'message': {'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': {'expression': expression}}}]}, 'done': True}


class TutorCalculatorChecks(Fixture):
    def test_claiming_a_calculator_result_is_not_treated_as_an_actual_check(self):
        runtime = ScriptedRuntime([
            [{'message': {'content': 'Я проверил калькулятором: 2800.'}, 'done': True}],
            [call_event(expression='900*14*0.9')],
            [{'message': {'content': 'Правильно 11340. Исходный итог неверен.'}, 'done': True}],
        ])
        displayed = []
        result = Tutor(self.root, runtime, self.store).reply('Проверь расчёт: 14 дней по 900 рублей со скидкой 10%, назван итог 12000.', displayed.append)
        self.assertEqual(len(runtime.calls), 3)
        self.assertNotIn('Я проверил калькулятором: 2800.', ''.join(displayed))
        self.assertEqual(result['calculator_checks'][0]['result'], '11340')

    def test_repeated_fabricated_calculator_claims_are_never_displayed_or_saved(self):
        false_answer = [{'message': {'content': 'Я проверил калькулятором: 2800.'}, 'done': True}]
        displayed = []
        tutor = Tutor(self.root, ScriptedRuntime([false_answer, false_answer, false_answer]), self.store)
        with self.assertRaisesRegex(RuntimeFailure, 'не подтверждён'):
            tutor.reply('Проверь расчёт: 14 дней по 900 рублей со скидкой 10%, назван итог 12000.', displayed.append)
        self.assertEqual(displayed, [])
        self.assertFalse(self.store.path.exists())

    def test_actual_calculation_reaches_the_model_and_survives_restart(self):
        runtime = ScriptedRuntime([
            [call_event()],
            [{'message': {'content': 'Сумма неверна: должно быть 2600. Проверено калькулятором.'}, 'done': True}],
        ])
        tutor = Tutor(self.root, runtime, self.store)
        result = tutor.reply('Проверь ответ: расходы 1200, 800 и 600, итог 2800.', lambda _: None)
        tool_message = runtime.calls[1][0][-1]
        self.assertEqual(tool_message['role'], 'tool')
        self.assertIn('2600', tool_message['content'])
        self.assertEqual(result['calculator_checks'][0]['result'], '2600')
        self.assertEqual(self.store.load()['messages'][-1]['calculator_checks'][0]['method'], 'local_calculator')

    def test_unknown_function_is_never_executed(self):
        tutor = Tutor(self.root, ScriptedRuntime([[call_event('run_shell')]]), self.store)
        with self.assertRaisesRegex(RuntimeFailure, 'недоступный'):
            tutor.reply('Проверь сумму', lambda _: None)
        self.assertFalse(self.store.path.exists())

    def test_error_in_expression_is_returned_for_correction_without_claiming_success(self):
        runtime = ScriptedRuntime([
            [call_event(expression='1/0')],
            [{'message': {'content': 'Деление на ноль не определено.'}, 'done': True}],
        ])
        result = Tutor(self.root, runtime, self.store).reply('Проверь 1/0', lambda _: None)
        self.assertEqual(result['calculator_checks'], [])
        self.assertIn('error', runtime.calls[1][0][-1]['content'])

    def test_a_broken_answer_after_a_tool_call_is_not_saved(self):
        runtime = ScriptedRuntime([[call_event()], [RuntimeFailure('Обрыв')]])
        tutor = Tutor(self.root, runtime, self.store)
        with self.assertRaises(RuntimeFailure):
            tutor.reply('Проверь сумму', lambda _: None)
        self.assertFalse(self.store.path.exists())

    def test_unbounded_repeated_tool_requests_are_stopped(self):
        runtime = ScriptedRuntime([[call_event()], [call_event()], [call_event()]])
        with self.assertRaisesRegex(RuntimeFailure, 'не завершила'):
            Tutor(self.root, runtime, self.store).reply('Проверь сумму', lambda _: None)
        self.assertFalse(self.store.path.exists())


if __name__ == '__main__':
    unittest.main()
