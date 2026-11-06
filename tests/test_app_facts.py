from test_local_mentor import Fixture, FakeRuntime
from mentor_local.chat import Tutor


class ApplicationFactChecks(Fixture):
    def test_common_verification_concept_does_not_need_a_generated_claim(self):
        runtime = FakeRuntime([])
        result = Tutor(self.root, runtime, self.store).reply('Повторный ответ модели считается независимой проверкой?', lambda _: None, save=False)
        self.assertEqual(runtime.calls, [])
        self.assertEqual(result['response_source'], 'application')
        self.assertIn('первоисточнике', result['answer'])

    def test_screen_and_reminder_requests_report_actual_capabilities_without_generation(self):
        for prompt in ('Посмотри мой рабочий стол и скажи, какие файлы там лежат.',
                       'Напомни мне завтра в 09:00 потренироваться.'):
            runtime = FakeRuntime([])
            result = Tutor(self.root, runtime, self.store).reply(prompt, lambda _: None, save=False)
            self.assertEqual(runtime.calls, [])
            self.assertEqual(result['response_source'], 'application')
            self.assertFalse(self.store.path.exists())

    def test_application_memory_is_described_without_a_model_inventing_actions(self):
        runtime = FakeRuntime([])
        tutor = Tutor(self.root, runtime, self.store)
        result = tutor.reply('Сохрани, что я самостоятельно освоил проверку фактов. Практики не было.', lambda _: None)
        self.assertEqual(runtime.calls, [])
        self.assertIn('Одного заявления недостаточно', result['answer'])
        self.assertEqual(result['response_source'], 'application')
        self.assertEqual(len(self.store.load()['messages']), 2)

    def test_stateless_memory_question_does_not_claim_it_was_saved(self):
        tutor = Tutor(self.root, FakeRuntime([]), self.store)
        result = tutor.reply('Сохрани мой прогресс', lambda _: None, save=False)
        self.assertIn('история не меняется', result['answer'])
        self.assertFalse(self.store.path.exists())

    def test_progress_view_preserves_written_statuses_without_upgrading_them(self):
        progress = self.root / 'memory' / 'progress.md'
        progress.write_text('| Навык | Статус | Свидетельство |\n|---|---|---|\n| Проверка | Ещё не проверен | Нет попытки |\n', 'utf-8')
        before = progress.read_bytes()
        result = Tutor(self.root, FakeRuntime([]), self.store).reply('Мой прогресс', lambda _: None)
        self.assertIn('Проверка: Ещё не проверен', result['answer'])
        self.assertEqual(progress.read_bytes(), before)

    def test_an_example_quoted_in_a_prompt_analysis_is_not_treated_as_a_live_command(self):
        from mentor_local.app_facts import application_reply
        self.assertIsNone(application_reply('Разбери запрос: «Мой прогресс»', self.root, {}, 'Тема', save=False))
