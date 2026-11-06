import unittest

from mentor_local.chat import direct_result, result_only_requested


class DirectOutputChecks(unittest.TestCase):
    def test_stock_introduction_is_removed_from_the_message_ready_for_copying(self):
        text = 'Только результат. Напиши сообщение о переносе встречи.'
        self.assertEqual(direct_result(text, 'Вот готовое сообщение:\n\n«Встреча в 15:00.»'), 'Встреча в 15:00.')

    def test_quoted_instruction_for_analysis_is_not_treated_as_a_live_command(self):
        for prompt in ['Разбери запрос: «Только результат: напиши сообщение».',
                       'Объясни, когда полезна команда "Только результат".',
                       'Разбери запрос:\n"Только результат.\nНапиши сообщение."',
                       'Разбери запрос:\n```\nТолько результат.\nНапиши сообщение.\n```']:
            self.assertFalse(result_only_requested(prompt))
        self.assertTrue(result_only_requested('Сократи эту фразу. Только текст сообщения.'))

    def test_real_content_and_ordinary_explanations_are_preserved(self):
        examples = [
            ('Только результат: поправь пунктуацию.', 'Вот готовое сообщение: его уже отправили.'),
            ('Объясни результат', 'Вот готовое сообщение:\n\n«Встреча в 15:00.»'),
            ('Только результат: напиши сообщение.', 'Добрый день!\nВстреча в 15:00.'),
        ]
        for prompt, answer in examples:
            self.assertEqual(direct_result(prompt, answer), answer)
