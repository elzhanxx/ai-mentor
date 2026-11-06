"""Session closure cites synthetic user attempts without model skill attribution."""

import copy

from mentor_local.app_facts import completed_practice_reply
from mentor_local.chat import Tutor
from test_local_mentor import FakeRuntime, Fixture


class PracticeClosureChecks(Fixture):
    def test_saved_closure_cites_latest_two_user_attempts_without_calling_model(self):
        first = 'Моя попытка: составь план подготовки отчёта.'
        revised = 'Уточню: нужен список трёх шагов, срок пока неизвестен.'
        last = 'Теперь так: составь три шага подготовки отчёта без выдуманного срока.'
        runtime = FakeRuntime([])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.state['messages'] = [
            {'role': 'user', 'content': first},
            {'role': 'assistant', 'content': 'Пример шаблона: срок, аудитория, формат.'},
            {'role': 'user', 'content': revised},
            {'role': 'assistant', 'content': 'Ты самостоятельно проанализировал все ограничения и освоил проверку.'},
            {'role': 'user', 'content': last},
            {'role': 'assistant', 'content': 'Проверь, ясен ли желаемый результат.'},
        ]
        progress_before = (self.root / 'memory' / 'progress.md').read_bytes()
        emitted = []
        result = tutor.reply('Закончили. Дай короткий итог.', emitted.append)
        self.assertEqual(runtime.calls, [])
        self.assertEqual(result['response_source'], 'application')
        self.assertIn('В переписке есть твои попытки', result['answer'])
        self.assertIn(revised, result['answer'])
        self.assertIn(last, result['answer'])
        self.assertNotIn(first, result['answer'])
        self.assertNotIn('освоил проверку', result['answer'])
        self.assertNotIn('самостоятельно проанализировал', result['answer'])
        self.assertIn('Проверь, ясен ли желаемый результат.', result['answer'])
        self.assertEqual(emitted, [result['answer']])
        reopened = Tutor(self.root, runtime, self.store)
        self.assertEqual(reopened.state['messages'][-2]['content'], 'Закончили. Дай короткий итог.')
        self.assertEqual(reopened.state['messages'][-1]['content'], result['answer'])
        self.assertEqual(reopened.state['messages'][-1]['response_source'], 'application')
        self.assertEqual((self.root / 'memory' / 'progress.md').read_bytes(), progress_before)

    def test_tutor_examples_and_earlier_unmarked_revision_are_not_user_evidence(self):
        state = {'messages': [
            {'role': 'user', 'content': 'Уточню: нужен короткий ответ.'},
            {'role': 'assistant', 'content': 'Моя попытка: 1200+800+600=2600. Теперь так: пример решения.'},
            {'role': 'user', 'content': 'Начать'},
            {'role': 'assistant', 'content': 'Ты уже самостоятельно нашёл ошибку и освоил арифметику.'},
            {'role': 'user', 'content': 'Документ:\nМоя попытка: это текст учебного примера.'},
            {'role': 'assistant', 'content': 'Прочитали пример.'},
        ]}
        before = copy.deepcopy(state)
        answer = completed_practice_reply('Закончили', state)
        self.assertIn('нет явно отмеченных попыток', answer)
        self.assertNotIn('нет навыков', answer)
        self.assertNotIn('освоил арифметику', answer)
        self.assertNotIn('1200+800+600', answer)
        self.assertNotIn('это текст учебного примера', answer)
        self.assertEqual(state, before)

    def test_first_attempt_is_quoted_verbatim_and_followup_requires_prior_attempt(self):
        attempt = 'Моя попытка: «Сократи текст».\nОставь две строки и дату 15:00.'
        state = {'messages': [
            {'role': 'user', 'content': 'Теперь так: это ещё не отмеченная попытка.'},
            {'role': 'assistant', 'content': 'Подсказка.'},
            {'role': 'user', 'content': attempt},
            {'role': 'assistant', 'content': 'Обратная связь.'},
        ]}
        answer = completed_practice_reply('ЗАКОНЧИЛИ!', state)
        self.assertIn(attempt, answer)
        self.assertNotIn('это ещё не отмеченная попытка', answer)
        self.assertNotIn('самостоятельно', answer)

    def test_stateless_closure_does_not_change_actual_state_or_disk(self):
        runtime = FakeRuntime([])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.state['messages'] = [
            {'role': 'user', 'content': 'Моя попытка: напиши два пункта плана.'},
            {'role': 'assistant', 'content': 'Понятны действие и формат.'},
        ]
        self.store.save(tutor.state)
        before_state = copy.deepcopy(tutor.state)
        before_disk = self.store.path.read_bytes()
        result = tutor.reply('Закончили', lambda _: None, save=False)
        self.assertEqual(result['response_source'], 'application')
        self.assertEqual(runtime.calls, [])
        self.assertEqual(tutor.state, before_state)
        self.assertEqual(self.store.path.read_bytes(), before_disk)

    def test_empty_history_does_not_invent_practice_or_tutor_help(self):
        answer = completed_practice_reply('Закончили', {'messages': []})
        self.assertIn('нет явно отмеченных попыток', answer)
        self.assertNotIn('Ответы наставника', answer)
        self.assertIsNone(completed_practice_reply('Продолжить', {'messages': []}))
        self.assertIsNone(completed_practice_reply('Закончились примеры?', {'messages': []}))
        self.assertIsNone(completed_practice_reply('Закончили ли мы упражнение?', {'messages': []}))

    def test_closure_keeps_the_actual_checking_step_instead_of_returning_to_lesson_one(self):
        action = 'проверь, следует ли вывод о сокращении на 30% из исходных данных.'
        state = {'messages': [
            {'role': 'user', 'content': 'Моя попытка: правильная сумма 2600.'},
            {'role': 'assistant', 'content': 'Твой следующий шаг: ' + action},
        ]}
        answer = completed_practice_reply('Закончили.', state)
        self.assertIn(action.casefold(), answer.casefold())
        self.assertNotIn('желаемый результат', answer)

    def test_large_attempts_do_not_create_an_unbounded_closing_reply(self):
        state = {'messages': [
            {'role': 'user', 'content': 'Моя попытка: ' + 'длинный текст ' * 700},
            {'role': 'assistant', 'content': 'Есть ограничения.'},
            {'role': 'user', 'content': 'Теперь так: ' + 'другой текст ' * 700},
            {'role': 'assistant', 'content': 'Понятно.'},
        ]}
        answer = completed_practice_reply('Закончили', state)
        self.assertLess(len(answer), 1900)
        self.assertIn('(фрагмент)', answer)
