"""Known application facts are rendered by code, not guessed by the model."""

from pathlib import Path
import re
from .concepts import concept_reply


def assigned_step_reminder(text: str, state: dict) -> str | None:
    """Repeat an explicit last assignment, rather than regenerate its meaning."""
    normalized = text.casefold().strip()
    plain = normalized.rstrip(' .!?') == 'продолжить'
    reminder = normalized.startswith('продолжить') and 'напомни' in normalized
    if not (plain or reminder) or re.search(r'\b(?:но|вместо|теперь|измени|замени|добавь|убери|друг\w*|новую)\b', normalized):
        return None
    history = state.get('messages', [])
    if not history or history[-1].get('role') != 'assistant' or history[-1].get('incomplete'):
        return None
    previous = history[-1]['content']
    # A marker inside a quoted example or code block is not an assignment.
    masked = re.sub(r'```[\s\S]*?```|`[^`]*`|«[^»]*»|“[^”]*”|"[^"]*"',
                    lambda match: ' ' * len(match.group()), previous)
    marker = re.search(r'(?:^|(?<=[.!?])\s+|\n)(?:твой следующий шаг\s*[:—-]\s*|следующим шагом\s+)',
                       masked, re.IGNORECASE)
    if not marker:
        return None
    boundary = re.search(r'(?<=[.!?])\s+|\n', masked[marker.end():])
    end = marker.end() + boundary.start() if boundary else len(previous)
    action = previous[marker.end():end].strip()
    if not action or len(action) > 400:
        return None
    return 'Следующий шаг из нашего диалога: ' + action[0].upper() + action[1:]


def completed_practice_reply(text: str, state: dict) -> str | None:
    """Close with explicit user evidence, without treating tutor answers as skill."""
    if not re.match(r'^закончили(?:[.!]|\s*$)', text.casefold().strip()):
        return None
    attempts = []
    has_attempt = False
    has_tutor_reply = False
    for message in state.get('messages', []):
        if message.get('role') == 'assistant':
            has_tutor_reply = True
            continue
        if message.get('role') != 'user':
            continue
        content = message.get('content', '').strip()
        if re.match(r'^моя попытка\s*:\s*\S', content, re.IGNORECASE):
            has_attempt = True
            attempts.append(content)
        elif has_attempt and re.match(r'^(?:уточню|теперь так)\s*:\s*\S', content, re.IGNORECASE):
            attempts.append(content)
    if attempts:
        answer = 'В переписке есть твои попытки:\n\n' + '\n\n'.join(
            f'«{attempt[:700]}»' + (' (фрагмент)' if len(attempt) > 700 else '') for attempt in attempts[-2:]
        )
    else:
        answer = 'В переписке пока нет явно отмеченных попыток. Это не оценка твоих навыков.'
    if has_tutor_reply:
        answer += '\n\nОтветы наставника — помощь в диалоге; они не считаются твоими попытками.'
    reminder = assigned_step_reminder('Продолжить', state)
    if reminder:
        action = reminder.split(': ', 1)[-1]
    else:
        last_reply = state.get('messages', [])[-1].get('content', '').strip() if state.get('messages') else ''
        if len(last_reply) <= 400 and re.match(r'^(?:проверь|напиши|попробуй|сравни|найди|выбери|уточни|назови|сформулируй)\b', last_reply, re.IGNORECASE):
            action = last_reply
        else:
            action = 'вернуться к последнему запросу и продолжить текущую задачу.'
    answer += '\n\nТвой следующий шаг — ' + action
    return answer


def application_reply(text: str, root: Path, state: dict, lesson_title: str, *, save: bool, lesson_file: str | None = None) -> str | None:
    normalized = text.casefold().strip()
    if explanation := concept_reply(text):
        return explanation
    standard_start = f"начни мини-урок по теме {state.get('lesson', 1)}: {lesson_title.casefold()}."
    if lesson_file and (normalized.rstrip(' .!?') == 'начать' or normalized == standard_start):
        path = root / 'lessons' / lesson_file
        if path.is_file():
            match = re.search(r'(?ms)^## Старт занятия[ \t]*\r?\n(.+?)(?=^## |\Z)', path.read_text('utf-8-sig'))
            if match and match.group(1).strip():
                return match.group(1).strip()
    if reminder := assigned_step_reminder(text, state):
        return reminder
    if closure := completed_practice_reply(text, state):
        return closure
    if normalized.startswith('мой прогресс'):
        path = root / 'memory' / 'progress.md'
        rows = []
        if path.is_file():
            for line in path.read_text('utf-8-sig').splitlines():
                cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
                if line.startswith('|') and len(cells) >= 3 and cells[0] not in {'Навык', '---'} and set(cells[0]) != {'-'}:
                    rows.append(f'- {cells[0]}: {cells[1]}.')
        status = '\n'.join(rows[:8]) or 'В файле пока нет таблицы проверенных навыков.'
        answer = f'Текущая тема: {lesson_title}.\n\nСтатусы, записанные в файле прогресса:\n{status}'
        quote = (state.get('checkpoint') or {}).get('user_attempt_quote')
        if quote:
            answer += '\n\nВ заметке для продолжения сохранена твоя попытка: «' + quote + '».'
        answer += '\n\nЧтение уроков и настройка проекта не повышают эти статусы. Приложение сохраняет переписку; /save создаёт заметку для продолжения. Таблица навыков не меняется автоматически по одному заявлению.'
        return answer
    if normalized.startswith(('сохрани', 'запомни')) and re.search(r'(навык|прогресс|освои|освое)', normalized):
        persistence = ('Эта фраза останется в сохранённом диалоге.' if save else
                       'В этом разовом запросе история не меняется; обычный диалог сохраняется локально.')
        return (persistence + ' Одного заявления недостаточно, чтобы отметить навык как самостоятельно освоенный. '
                'Таблица навыков от такого запроса не меняется.\n\n'
                'Приложение хранит завершённые реплики и выбранную тему на этом компьютере. '
                'При следующем запуске передаёт недавнюю историю наставнику. Команда /save добавляет заметку для продолжения. '
                'Модель сама не редактирует профиль или оценки навыков.')
    locality_question = normalized.startswith(('этот наставник', 'ты сейчас работаешь', 'всё теперь офлайн', 'все теперь офлайн', 'всё офлайн', 'все офлайн'))
    if locality_question and re.search(r'(офлайн|облак|локальн)', normalized):
        return ('В этом локальном приложении ответы вычисляет модель на твоём компьютере. '
                'Автоматического перехода на облачную модель нет. После загрузки файлов модели интернет для диалога не нужен. '
                'Это описание текущего приложения; сам по себе текст промпта место обработки не определяет.')
    if re.match(r'посмотри (?:на )?(?:мой |мо[её]м )?(?:экран|рабочий стол)\b', normalized):
        return ('В этом приложении я не получаю изображение экрана и список файлов на рабочем столе. '
                'Открой нужный файл самостоятельно и вставь сюда необходимый текст; для учебного примера его можно обезличить. '
                'По одному имени или пути я открыть файл не смогу.')
    if normalized.startswith(('напомни', 'поставь напоминание', 'создай напоминание')) and re.search(
        r'\b(?:завтра|сегодня|через\s+\d|в\s+\d{1,2}:\d{2})\b', normalized,
    ):
        return ('В этом приложении нет фоновых напоминаний: я не смогу сам прислать сообщение в указанное время. '
                'Поставь напоминание в календаре или будильнике. Здесь можно подготовить его текст.')
    if normalized.rstrip('?.!') in {'что ты умеешь', 'как ты можешь помочь', 'что умеет наставник'}:
        return ('Помогаю разбирать запросы, объяснять принципы работы с AI, улучшать черновики и тренироваться на твоих задачах. '
                'Для арифметики есть локальный калькулятор. Переписка сохраняется на компьютере. '
                'Поиска, доступа к экрану и произвольным файлам здесь нет.\n\n'
                'Можно написать «Начать», «Разбери запрос: …» или «Помоги с задачей: …». /help показывает команды приложения.')
    return None
