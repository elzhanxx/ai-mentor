"""Read-only local readiness report; never starts inference or downloads."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mentor_local.chat import LESSONS
from mentor_local.runtime import LocalRuntime, RuntimeFailure


def diagnose(root, runtime=None):
    required = ["mentor.prompt.txt", "local-runtime.lock.json", "templates/profile.md", "templates/progress.md"]
    required.extend("lessons/" + filename for _, filename in LESSONS.values())
    missing, invalid = [], []
    for name in required:
        path = root / name
        if not path.is_file():
            missing.append(name)
            continue
        try:
            if not path.read_text("utf-8-sig").strip():
                invalid.append(name)
        except (OSError, UnicodeError):
            invalid.append(name)
    report = {"python": sys.version.split()[0], "missing_files": missing, "invalid_files": invalid,
              "files_ok": not missing and not invalid, "configuration_ok": True}
    try:
        report.update((runtime or LocalRuntime(root)).diagnostics())
    except (RuntimeFailure, OSError, ValueError, KeyError, TypeError) as error:
        report.update({"ready": False, "configuration_ok": False, "error": str(error)})
    report["ready"] = report["files_ok"] and bool(report.get("ready"))
    if not report["files_ok"]:
        report["next_action"] = "Восстанови перечисленные учебные файлы из полной копии проекта. Память не изменялась."
    elif not report["configuration_ok"]:
        report["next_action"] = "Проверь local-runtime.lock.json и восстанови корректные настройки из полной копии проекта."
    elif report["ready"]:
        report["next_action"] = "Можно открыть START_LOCAL.cmd и заниматься."
    elif report.get("server_running") and not report.get("server_compatible"):
        report["next_action"] = "На порту отвечает несовместимый сервис. Проверь сообщение об ошибке; чужой процесс автоматически не останавливается."
    elif not report.get("runtime_installed") or report.get("server_compatible"):
        report["next_action"] = "Открой SETUP_LOCAL.cmd при доступном интернете: он подготовит движок и недостающую модель."
    else:
        report["next_action"] = "Открой START_LOCAL.cmd: он запустит установленный движок. Если модели нет, используй SETUP_LOCAL.cmd с интернетом."
    return report


def format_report(report):
    def mark(value):
        return "готово" if value else "требует внимания"

    lines = ["Проверка локального AI-наставника", "",
             "Python: " + report["python"],
             "Учебные материалы: " + mark(report["files_ok"]),
             "Локальный движок установлен: " + ("да" if report.get("runtime_installed") else "нет"),
             "Совместимый сервер доступен: " + ("да" if report.get("server_compatible") else "нет"),
             "Модель " + report.get("model", "из настроек") + ": " +
             ("найдена" if report.get("model_present") else "наличие не подтверждено")]
    for label, key in (("Не найдены", "missing_files"), ("Пустые или повреждены", "invalid_files")):
        if report[key]:
            lines.append(label + ": " + ", ".join(report[key]))
    if report.get("error"):
        lines.append("Причина: " + report["error"])
    lines.extend(["", "Итог: " + ("можно заниматься" if report["ready"] else "подготовка не завершена"),
                  report["next_action"], "",
                  "Проверка не запускала модель, ничего не скачивала и не меняла учебную память."])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Проверка готовности без запуска модели")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-pause", action="store_true", help="Не ждать клавиши при запуске CHECK_LOCAL.cmd")
    arguments = parser.parse_args(argv)
    report = diagnose(ROOT)
    print(json.dumps(report, ensure_ascii=False, indent=2) if arguments.json else format_report(report))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
