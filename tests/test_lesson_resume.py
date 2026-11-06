"""A learner may pause before attempting any of the eight prepared exercises."""

import json
from pathlib import Path
import shutil

from mentor_local.chat import LESSONS, Tutor
from mentor_local.storage import SessionStore
from test_local_mentor import FakeRuntime, Fixture


class PreparedLessonResumeChecks(Fixture):
    def test_each_lesson_keeps_its_pending_action_through_finish_note_and_reopening(self):
        project = Path(__file__).resolve().parents[1]
        for number, (title, filename) in LESSONS.items():
            with self.subTest(lesson=number):
                shutil.copy2(project / 'lessons' / filename, self.root / 'lessons' / filename)
                note = {'topic': 'Неверно придуманная тема', 'user_attempt_quote': '', 'next_step': 'Придуманное другое задание'}
                runtime = FakeRuntime([{'message': {'content': json.dumps(note)}, 'done': True, 'done_reason': 'stop'}])
                store = SessionStore(self.root / 'sessions', f'topic-{number}')
                tutor = Tutor(self.root, runtime, store)
                tutor.select_lesson(number)
                started = tutor.reply('Начать', lambda _: None)
                self.assertEqual(runtime.calls, [])
                self.assertIn('Твой следующий шаг:', started['answer'])
                closed = tutor.reply('Закончили.', lambda _: None)
                self.assertIn('нет явно отмеченных попыток', closed['answer'])
                checkpoint = tutor.checkpoint()
                reopened = Tutor(self.root, runtime, SessionStore(store.directory, store.session_id))
                continued = reopened.reply('Продолжить', lambda _: None)
                self.assertEqual(len(runtime.calls), 1)  # Only the synthetic checkpoint request.
                self.assertEqual(continued['response_source'], 'application')
                self.assertIn(checkpoint['next_step'], continued['answer'])
                self.assertNotIn('Придуманное другое задание', continued['answer'])
                self.assertEqual(checkpoint['user_attempt_quote'], '')
                self.assertIn(title, checkpoint['topic'])
