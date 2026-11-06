"""A dependency-free Russian terminal chat with the local tutor."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from .chat import LESSONS, Tutor
from .console import waiting_status
from .runtime import LocalRuntime, RuntimeFailure
from .storage import SessionStore, fresh_session, initialize_memory


ROOT = Path(__file__).resolve().parents[1]
HELP = """Пиши обычными словами: «Начать», «Продолжить», «Разбери запрос: …».

/help       — эта подсказка
/lessons    — восемь тем обучения
/lesson 3   — выбрать тему и начать мини-урок
/where      — тема, история и место сохранения
/save       — сохранить короткую заметку о месте остановки
/new        — новый диалог; предыдущий останется в архиве
/exit       — выйти; завершённые ответы уже сохранены

Для нескольких строк: /paste, затем текст; отдельная строка /end завершает ввод.
Ctrl+C останавливает текущий ответ. Командная строка и интернет модели недоступны.
"""


def emit(text: str) -> None:
    print(text, end="", flush=True)


def save_checkpoint(tutor: Tutor) -> None:
    print('Составляю заметку…', flush=True)
    with waiting_status('Составляю заметку'):
        note = tutor.checkpoint()
    if note:
        print(f"Тема: {note['topic']}\nСледующий шаг: {note['next_step']}")
        print('Заметка сохранена. Оценка навыков автоматически не меняется.\n')
    else:
        print('В этом диалоге пока нет сообщений.\n')


def answer_turn(tutor: Tutor, text: str) -> dict:
    print('Готовлю ответ на этом компьютере… Ctrl+C — остановить.', flush=True)
    with waiting_status():
        result = tutor.reply(text, lambda _: None)
    print('Наставник> ' + result['answer'])
    return result


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Локальный AI-наставник")
    parser.add_argument("--check", action="store_true", help="Проверка без генерации ответа")
    parser.add_argument("--ask", help="Разовый запрос без изменения истории")
    parser.add_argument("--json", action="store_true", help="Машиночитаемый результат --ask")
    parser.add_argument("--session", default="main", help="Имя отдельного локального диалога")
    args = parser.parse_args()
    if args.json and args.ask is None and not args.check:
        parser.error("--json используется с --ask или --check.")
    if args.ask is not None and not args.ask.strip():
        parser.error("После --ask нужен непустой запрос.")
    runtime = LocalRuntime(ROOT)
    if args.check:
        result = runtime.diagnostics()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ready"] else 1
    initialize_memory(ROOT)
    runtime.start(progress=(lambda _: None) if args.json else print)
    if not runtime.model_present():
        raise RuntimeFailure("Модель ещё не загружена. Запусти SETUP_LOCAL.cmd при доступном интернете.")
    store = SessionStore(ROOT / "memory" / "local", args.session)
    tutor = Tutor(ROOT, runtime, store)
    if args.ask is not None:
        result = tutor.reply(args.ask, (lambda _: None) if args.json else emit, save=False)
        print(json.dumps(result, ensure_ascii=False) if args.json else "\n")
        return 0
    print("\nМой AI-наставник · локальная модель · русский язык")
    print("История сохраняется на этом компьютере. /help — команды, /exit — выход.\n")
    if tutor.state["messages"]:
        print(f"Продолжаем диалог: {len(tutor.state['messages']) // 2} завершённых обменов.")
        if note := tutor.state.get("checkpoint"):
            print(f"Следующий шаг из заметки: {note['next_step']}")
        print("\nПоследний ответ наставника:\n" + tutor.state["messages"][-1]["content"] + "\n")
        if tutor.state['messages'][-1].get('incomplete') is True:
            print('[Этот ответ достиг предела длины. Можно попросить продолжить.]\n')
    else:
        answer_turn(tutor, 'Начать')
        print("\n")
    while True:
        try:
            text = input("Вы> ").strip()
            if not text:
                continue
            if text in {"/exit", "/quit"}:
                print("Диалог сохранён. Следующий запуск продолжит его.")
                return 0
            if text == "/help":
                print(HELP)
                continue
            if text == "/lessons":
                for number, (title, _) in LESSONS.items():
                    print(f"{number}. {title}")
                continue
            if text == "/where":
                print(f"Тема {tutor.state['lesson']}: {LESSONS[tutor.state['lesson']][0]}")
                print(f"Завершённых обменов: {len(tutor.state['messages']) // 2}")
                print(f"История: {store.path}")
                print("Число сообщений не является оценкой навыков.\n")
                continue
            if text == "/new":
                archived = store.archive()
                updated = fresh_session(store.session_id)
                store.save(updated)
                tutor.state = updated
                print("Предыдущий диалог сохранён в архиве." if archived else "Создан новый диалог.")
                print("Напиши «Начать» или принеси свою задачу.\n")
                continue
            if text == "/save":
                save_checkpoint(tutor)
                continue
            if text.startswith("/lesson "):
                try:
                    number = int(text.split(maxsplit=1)[1])
                    if number not in LESSONS:
                        raise ValueError
                except ValueError:
                    print("Выбери тему от 1 до 8: /lesson 3\n")
                    continue
                tutor.select_lesson(number)
                text = f"Начни мини-урок по теме {number}: {LESSONS[number][0]}."
            elif text == "/paste":
                print("Введи текст. Отдельная строка /end завершит ввод.")
                lines = []
                while (line := input()) != "/end":
                    lines.append(line)
                text = "\n".join(lines).strip()
                if not text:
                    continue
            elif text.startswith("/"):
                print("Неизвестная команда. /help покажет доступные.\n")
                continue
            result = answer_turn(tutor, text)
            if result["done_reason"] == "length":
                print("\n[Достигнут предел длины ответа. Можно попросить продолжить.]")
            print("\n")
            if re.match(r'^закончили(?:[.!]|\s*$)', text.casefold()):
                save_checkpoint(tutor)
        except KeyboardInterrupt:
            print("\nОстановлено. Незавершённый ответ не добавлен в историю. /exit — выход.\n")
        except EOFError:
            return 0
        except (RuntimeFailure, ValueError, OSError) as error:
            print(f"\n{error}\n")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeFailure, ValueError, OSError) as error:
        print(f"\n{error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nОстановлено. Незавершённый ответ не добавлен в историю.", file=sys.stderr)
        raise SystemExit(130)
