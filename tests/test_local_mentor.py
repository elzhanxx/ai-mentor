"""Regression checks use synthetic fixtures, never the user's learning memory."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mentor_local.chat import CONTEXT_CHARACTERS, Tutor, build_messages
from mentor_local.runtime import RuntimeFailure
from mentor_local.storage import SessionStore, fresh_session, initialize_memory


class FakeRuntime:
    def __init__(self, events):
        self.events = events
        self.calls = []

    def chat(self, messages, **options):
        self.calls.append((messages, options))
        for event in self.events:
            if isinstance(event, Exception):
                raise event
            yield event


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mentor-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "memory").mkdir()
        (self.root / "lessons").mkdir()
        (self.root / "templates").mkdir()
        (self.root / "mentor.prompt.txt").write_text("Наставник: объясняй кратко.", "utf-8")
        for name in ("profile.md", "progress.md"):
            (self.root / "memory" / name).write_text("Учебная синтетическая память.", "utf-8")
            (self.root / "templates" / name).write_text("Новая пустая память.", "utf-8")
        (self.root / "lessons" / "01-first-request.md").write_text("Один принцип и одна попытка.", "utf-8")
        self.store = SessionStore(self.root / "memory" / "local")


class ConversationChecks(Fixture):
    def test_direct_result_does_not_receive_an_unrequested_exercise_script(self):
        lesson = self.root / 'lessons' / '01-first-request.md'
        lesson.write_text('## Одна попытка\nУЧЕБНЫЙ_МАРКЕР_УПРАЖНЕНИЯ\n', 'utf-8')
        messages = build_messages(self.root, fresh_session('main'), 'Только результат: сократи сообщение')
        self.assertNotIn('УЧЕБНЫЙ_МАРКЕР_УПРАЖНЕНИЯ', messages[0]['content'])

    def test_initial_lesson_does_not_include_the_hidden_exercise_solution(self):
        lesson = self.root / 'lessons' / '01-first-request.md'
        lesson.write_text('## Короткий пример\nПример.\n## Одна попытка\nСамостоятельная задача.\n## Обратная связь\nСЕКРЕТНЫЙ_УЧЕБНЫЙ_ОТВЕТ\n', 'utf-8')
        messages = build_messages(self.root, fresh_session('main'), 'Начать')
        self.assertIn('Самостоятельная задача', messages[0]['content'])
        self.assertNotIn('СЕКРЕТНЫЙ_УЧЕБНЫЙ_ОТВЕТ', messages[0]['content'])

    def test_feedback_about_an_exercise_does_not_start_the_lesson_again(self):
        lesson = self.root / 'lessons' / '01-first-request.md'
        lesson.write_text('## Одна попытка\nНОВОЕ_УПРАЖНЕНИЕ_ВМЕСТО_РАЗБОРА\n', 'utf-8')
        state = fresh_session('main')
        state['messages'] = [
            {'role': 'user', 'content': 'Дай упражнение'},
            {'role': 'assistant', 'content': 'Уточни просьбу «Составь план».'},
        ]
        messages = build_messages(self.root, state, 'Моя попытка к упражнению: план подготовки отчёта. Дай обратную связь.')
        self.assertNotIn('НОВОЕ_УПРАЖНЕНИЕ_ВМЕСТО_РАЗБОРА', messages[0]['content'])
        self.assertEqual(messages[-2]['content'], 'Уточни просьбу «Составь план».')

    def test_completed_exchange_survives_restart(self):
        runtime = FakeRuntime([
            {"message": {"content": "Понятный "}},
            {"message": {"content": "ответ"}, "done": True, "eval_count": 3},
        ])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.reply("Мой вопрос", lambda _: None)
        reopened = Tutor(self.root, runtime, self.store)
        self.assertEqual([x["content"] for x in reopened.state["messages"]], ["Мой вопрос", "Понятный ответ"])
        self.assertEqual((self.root / "memory" / "progress.md").read_text("utf-8"), "Учебная синтетическая память.")

    def test_length_limit_remains_visible_to_the_tutor_after_restart(self):
        runtime = FakeRuntime([{'message': {'content': 'Начало длинного ответа'}, 'done': True, 'done_reason': 'length'}])
        Tutor(self.root, runtime, self.store).reply('Объясни подробно', lambda _: None)
        reopened = Tutor(self.root, runtime, SessionStore(self.store.directory))
        self.assertIs(reopened.state['messages'][-1]['incomplete'], True)
        messages = build_messages(self.root, reopened.state, 'Продолжи с места остановки')
        self.assertIn('остановлен по пределу длины', messages[0]['content'])
        self.assertEqual(messages[-2]['content'], 'Начало длинного ответа')

    def test_interrupted_stream_never_records_fake_answer(self):
        runtime = FakeRuntime([{"message": {"content": "Часть ответа"}}, RuntimeFailure("Обрыв")])
        tutor = Tutor(self.root, runtime, self.store)
        with self.assertRaises(RuntimeFailure):
            tutor.reply("Вопрос", lambda _: None)
        self.assertEqual(tutor.state["messages"], [])
        self.assertFalse(self.store.path.exists())

    def test_eof_without_done_is_not_a_completed_exchange(self):
        runtime = FakeRuntime([{"message": {"content": "Недописанный ответ"}}])
        tutor = Tutor(self.root, runtime, self.store)
        with self.assertRaisesRegex(RuntimeFailure, "оборвался"):
            tutor.reply("Вопрос", lambda _: None)
        self.assertFalse(self.store.path.exists())

    def test_stateless_request_leaves_existing_history_unchanged(self):
        state = fresh_session("main")
        state["messages"] = [
            {"role": "user", "content": "Старое сообщение"},
            {"role": "assistant", "content": "Старый ответ"},
        ]
        self.store.save(state)
        before = self.store.path.read_bytes()
        tutor = Tutor(self.root, FakeRuntime([{"message": {"content": "Ответ"}, "done": True}]), self.store)
        tutor.reply("Проверочный запрос", lambda _: None, save=False)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_invented_checkpoint_quote_is_discarded(self):
        note = {"topic": "Цель", "user_attempt_quote": "Я уже освоил всё", "next_step": "Одна попытка"}
        runtime = FakeRuntime([{"message": {"content": json.dumps(note)}, "done": True}])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.state["messages"] = [
            {"role": "user", "content": "Начать"},
            {"role": "assistant", "content": "Первая попытка"},
        ]
        self.assertEqual(tutor.checkpoint()["user_attempt_quote"], "")
        self.assertIn("не подтверждает", tutor.state["checkpoint"]["source"])

    def test_real_quote_kept_without_changing_skill_ratings(self):
        note = {"topic": "Цель", "user_attempt_quote": "План поездки на два дня", "next_step": "Добавить ограничения"}
        runtime = FakeRuntime([{"message": {"content": json.dumps(note)}, "done": True}])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.state["messages"] = [
            {"role": "user", "content": "План поездки на два дня в таблице"},
            {"role": "assistant", "content": "Теперь добавь ограничения"},
        ]
        before = (self.root / "memory" / "progress.md").read_bytes()
        self.assertEqual(tutor.checkpoint()["user_attempt_quote"], note["user_attempt_quote"])
        self.assertEqual((self.root / "memory" / "progress.md").read_bytes(), before)

    def test_checkpoint_is_not_created_for_empty_conversation(self):
        runtime = FakeRuntime([])
        tutor = Tutor(self.root, runtime, self.store)
        self.assertIsNone(tutor.checkpoint())
        self.assertEqual(runtime.calls, [])

    def test_history_remains_intact_when_context_is_shortened(self):
        state = fresh_session("main")
        for index in range(20):
            state["messages"].extend([
                {"role": "user", "content": f"Вопрос {index} " + "а" * 1000},
                {"role": "assistant", "content": f"Ответ {index} " + "б" * 1000},
            ])
        original = copy.deepcopy(state)
        messages = build_messages(self.root, state, "Продолжить")
        self.assertEqual(state, original)
        self.assertIn("не вошли", messages[0]["content"])
        self.assertEqual(messages[1]["role"], "user")
        self.assertIn("Вопрос 19", str(messages))
        self.assertNotIn("Вопрос 0 ", str(messages))
        self.assertLessEqual(sum(len(item['content']) for item in messages), CONTEXT_CHARACTERS)
        self.assertEqual([item['role'] for item in messages[1:-1]], ['user', 'assistant'] * ((len(messages) - 2) // 2))

    def test_failed_checkpoint_does_not_change_saved_or_in_memory_state(self):
        note = {"topic": "Цель", "user_attempt_quote": "Моя попытка", "next_step": "Добавить формат"}
        tutor = Tutor(self.root, FakeRuntime([{"message": {"content": json.dumps(note)}, "done": True}]), self.store)
        tutor.state['messages'] = [
            {'role': 'user', 'content': 'Моя попытка'},
            {'role': 'assistant', 'content': 'Добавь ограничения'},
        ]
        self.store.save(tutor.state)
        before_state = copy.deepcopy(tutor.state)
        before_disk = self.store.path.read_bytes()
        with patch.object(self.store, 'save', side_effect=OSError('Диск недоступен')):
            with self.assertRaises(OSError):
                tutor.checkpoint()
        self.assertEqual(tutor.state, before_state)
        self.assertEqual(self.store.path.read_bytes(), before_disk)

    def test_incomplete_or_truncated_checkpoint_never_replaces_previous_note(self):
        note = {"topic": "Цель", "user_attempt_quote": "", "next_step": "Попробовать"}
        for events in ([], [{'message': {'content': json.dumps(note)}}], [
            {'message': {'content': json.dumps(note)}, 'done': True, 'done_reason': 'length'}
        ]):
            with self.subTest(events=events):
                tutor = Tutor(self.root, FakeRuntime(events), self.store)
                tutor.state['messages'] = [
                    {'role': 'user', 'content': 'Начать'},
                    {'role': 'assistant', 'content': 'Один пример'},
                ]
                before = copy.deepcopy(tutor.state)
                with self.assertRaises(RuntimeFailure):
                    tutor.checkpoint()
                self.assertEqual(tutor.state, before)

    def test_checkpoint_quote_cannot_come_from_history_omitted_from_context(self):
        note = {'topic': 'Цель', 'user_attempt_quote': 'Старая попытка', 'next_step': 'Новая попытка'}
        tutor = Tutor(self.root, FakeRuntime([{'message': {'content': json.dumps(note)}, 'done': True}]), self.store)
        tutor.state['messages'] = [
            {'role': 'user', 'content': 'Старая попытка'},
            {'role': 'assistant', 'content': 'Старый ответ'},
            {'role': 'user', 'content': 'Новая попытка ' + 'а' * 10000},
            {'role': 'assistant', 'content': 'Новый ответ ' + 'б' * 10000},
        ]
        self.assertEqual(tutor.checkpoint()['user_attempt_quote'], '')

    def test_lesson_change_is_committed_only_after_successful_save(self):
        tutor = Tutor(self.root, FakeRuntime([]), self.store)
        before = copy.deepcopy(tutor.state)
        with patch.object(self.store, 'save', side_effect=ValueError('Другое окно')):
            with self.assertRaises(ValueError):
                tutor.select_lesson(3)
        self.assertEqual(tutor.state, before)
        tutor.select_lesson(3)
        self.assertEqual(self.store.load()['lesson'], 3)

    def test_oversized_materials_give_actionable_error_without_calling_model(self):
        (self.root / 'mentor.prompt.txt').write_text('а' * CONTEXT_CHARACTERS, 'utf-8')
        runtime = FakeRuntime([])
        with self.assertRaisesRegex(ValueError, 'материал темы'):
            Tutor(self.root, runtime, self.store).reply('Начать', lambda _: None)
        self.assertEqual(runtime.calls, [])


class OutputSeparationChecks(Fixture):
    def test_split_paired_markers_never_reach_output_or_history(self):
        emitted = []
        case = self

        class GuardedRuntime(FakeRuntime):
            def chat(self, messages, **options):
                for event in super().chat(messages, **options):
                    case.assertEqual(emitted, [])
                    yield event
                    case.assertEqual(emitted, [])

        raw = '<think>service-only synthetic text</think>\nПолезный ответ.'
        events = [{'message': {'content': character}} for character in raw]
        events.append({'done': True})
        tutor = Tutor(self.root, GuardedRuntime(events), self.store)
        result = tutor.reply('Синтетический вопрос', emitted.append)
        self.assertEqual(emitted, ['Полезный ответ.'])
        self.assertEqual(result['answer'], 'Полезный ответ.')
        self.assertEqual(self.store.load()['messages'][-1]['content'], 'Полезный ответ.')
        self.assertNotIn('service-only', self.store.path.read_text('utf-8'))

    def test_missing_opening_marker_discards_all_prefix_even_across_chunks(self):
        emitted = []
        events = [{'message': {'content': piece}} for piece in (
            'service-only prefix', '</thi', 'nk', '>', '\nИтоговый ', 'ответ.'
        )]
        events[-1]['done'] = True
        tutor = Tutor(self.root, FakeRuntime(events), self.store)
        result = tutor.reply('Вопрос', emitted.append)
        self.assertEqual(result['answer'], 'Итоговый ответ.')
        self.assertEqual(emitted, ['Итоговый ответ.'])
        self.assertNotIn('service-only', self.store.path.read_text('utf-8'))

    def test_tagless_answer_is_preserved_and_separate_service_field_is_ignored(self):
        runtime = FakeRuntime([
            {'message': {'thinking': 'service-only field', 'content': 'Обычный '}},
            {'message': {'content': 'ответ без тегов.'}, 'done': True},
        ])
        emitted = []
        tutor = Tutor(self.root, runtime, self.store)
        result = tutor.reply('Вопрос', emitted.append)
        self.assertEqual(result['answer'], 'Обычный ответ без тегов.')
        self.assertEqual(emitted, ['Обычный ответ без тегов.'])
        self.assertNotIn('service-only', self.store.path.read_text('utf-8'))

    def test_analysis_markers_are_removed_with_the_same_boundary(self):
        tutor = Tutor(self.root, FakeRuntime([
            {'message': {'content': '<analysis>service-only</ana'}},
            {'message': {'content': 'lysis>\nИтог.'}, 'done': True},
        ]), self.store)
        emitted = []
        self.assertEqual(tutor.reply('Вопрос', emitted.append)['answer'], 'Итог.')
        self.assertEqual(emitted, ['Итог.'])

    def test_unfinished_or_empty_service_blocks_are_neither_shown_nor_saved(self):
        for raw in ('<think>service-only', 'service-only</thi',
                    '<think>service-only</think>', '<analysis>service-only'):
            with self.subTest(raw=raw):
                tutor = Tutor(self.root, FakeRuntime([
                    {'message': {'content': raw}, 'done': True, 'done_reason': 'length'},
                ]), self.store)
                emitted = []
                with self.assertRaises(RuntimeFailure):
                    tutor.reply('Вопрос', emitted.append)
                self.assertEqual(emitted, [])
                self.assertEqual(tutor.state['messages'], [])
                self.assertFalse(self.store.path.exists())

    def test_interrupted_untagged_prefix_is_not_emitted_while_waiting_for_boundary(self):
        tutor = Tutor(self.root, FakeRuntime([
            {'message': {'content': 'service-only prefix'}}, RuntimeFailure('Обрыв'),
        ]), self.store)
        emitted = []
        with self.assertRaises(RuntimeFailure):
            tutor.reply('Вопрос', emitted.append)
        self.assertEqual(emitted, [])
        self.assertFalse(self.store.path.exists())

    def test_checkpoint_only_parses_public_json_after_service_block(self):
        note = {'topic': 'Цель', 'user_attempt_quote': '', 'next_step': 'Одна попытка'}
        runtime = FakeRuntime([{
            'message': {'content': 'service-only</think>\n' + json.dumps(note)}, 'done': True,
        }])
        tutor = Tutor(self.root, runtime, self.store)
        tutor.state['messages'] = [
            {'role': 'user', 'content': 'Начать'}, {'role': 'assistant', 'content': 'Пример'},
        ]
        self.assertEqual(tutor.checkpoint()['next_step'], 'Одна попытка')
        self.assertNotIn('service-only', self.store.path.read_text('utf-8'))


class PersistenceChecks(Fixture):
    def test_two_windows_do_not_silently_overwrite_a_newer_conversation(self):
        self.store.save(fresh_session('main'))
        another = SessionStore(self.store.directory)
        stale_state = another.load()
        current = self.store.load()
        current['messages'].extend([
            {'role': 'user', 'content': 'Новая реплика из первого окна'},
            {'role': 'assistant', 'content': 'Новый ответ'},
        ])
        self.store.save(current)
        with self.assertRaisesRegex(ValueError, 'другом окне'):
            another.save(stale_state)
        self.assertEqual(self.store.load()['messages'][-2]['content'], 'Новая реплика из первого окна')

    def test_stale_window_cannot_archive_newer_history(self):
        self.store.save(fresh_session('main'))
        stale = SessionStore(self.store.directory)
        stale.load()
        current = self.store.load()
        current['messages'] = [
            {'role': 'user', 'content': 'Новая реплика'},
            {'role': 'assistant', 'content': 'Новый ответ'},
        ]
        self.store.save(current)
        before = self.store.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'другом окне'):
            stale.archive()
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(len(list(self.store.directory.glob('*.json'))), 1)

    def test_write_lock_prevents_overlapping_revision_check_and_replace(self):
        self.store.save(fresh_session('main'))
        another = SessionStore(self.store.directory)
        state = another.load()
        before = self.store.path.read_bytes()
        with self.store._write_lock():
            with self.assertRaisesRegex(ValueError, 'другом окне'):
                another.save(state)
        self.assertEqual(self.store.path.read_bytes(), before)
        another.save(state)  # The lock was released; a later save can succeed.

    def test_failed_atomic_replace_preserves_state_and_history(self):
        state = fresh_session('main')
        self.store.save(state)
        state['messages'] = [
            {'role': 'user', 'content': 'Ещё вопрос'},
            {'role': 'assistant', 'content': 'Ещё ответ'},
        ]
        before_state = copy.deepcopy(state)
        before_disk = self.store.path.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('Ошибка записи')):
            with self.assertRaises(OSError):
                self.store.save(state)
        self.assertEqual(state, before_state)
        self.assertEqual(self.store.path.read_bytes(), before_disk)
        self.assertEqual(list(self.store.directory.glob('*.tmp')), [])

    def test_malformed_saved_state_never_reaches_the_ui_or_model(self):
        invalid_changes = [
            {'version': True}, {'lesson': True}, {'lesson': []},
            {'checkpoint': []}, {'checkpoint': {'topic': 'Тема'}},
            {'messages': [{'role': [], 'content': 'Текст'}]},
            {'messages': [{'role': 'user', 'content': 'Оборванная пара'}]},
        ]
        self.store.directory.mkdir(parents=True)
        for changes in invalid_changes:
            with self.subTest(changes=changes):
                state = fresh_session('main')
                state.update(changes)
                original = json.dumps(state, ensure_ascii=False).encode('utf-8')
                self.store.path.write_bytes(original)
                with self.assertRaises(ValueError):
                    self.store.load()
                self.assertEqual(self.store.path.read_bytes(), original)

    def test_corrupt_history_is_preserved(self):
        self.store.directory.mkdir(parents=True)
        self.store.path.write_text("not valid json", "utf-8")
        before = self.store.path.read_bytes()
        with self.assertRaises(ValueError):
            self.store.load()
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_profile_initialization_does_not_erase_existing_preferences(self):
        profile = self.root / "memory" / "profile.md"
        profile.write_text("Моя важная запись", "utf-8")
        (self.root / "memory" / "progress.md").unlink()
        initialize_memory(self.root)
        self.assertEqual(profile.read_text("utf-8"), "Моя важная запись")
        self.assertEqual((self.root / "memory" / "progress.md").read_text("utf-8"), "Новая пустая память.")

    def test_new_conversation_archives_the_previous_one(self):
        state = fresh_session("main")
        self.store.save(state)
        previous = self.store.path.read_bytes()
        archived = self.store.archive()
        self.assertFalse(self.store.path.exists())
        self.assertEqual(archived.read_bytes(), previous)
        self.assertEqual(self.store.load()["messages"], [])

    def test_session_name_cannot_escape_the_history_directory(self):
        for invalid in ("../profile", "a/b", "C:\\outside", "", "x" * 49, "CON", "nul", "com1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                SessionStore(self.root / "memory", invalid)


if __name__ == "__main__":
    unittest.main()
