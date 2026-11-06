"""Use the same Python version gate for local start, setup and checks."""

import runpy
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if sys.version_info < (3, 11):
        print("Для локального наставника нужен Python 3.11 или новее. "
              "Установи подходящую версию или используй START.cmd для варианта в Codex.", file=sys.stderr)
        return 2
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] not in {"start", "setup", "check", "tests"}:
        print("Действие: start, setup, check или tests.", file=sys.stderr)
        return 2
    action, remaining = arguments[0], arguments[1:]
    previous_path = list(sys.path)
    sys.path.insert(0, str(ROOT))
    previous_argv = sys.argv
    try:
        if action == "start":
            sys.argv = ["mentor_local"] + remaining
            runpy.run_module("mentor_local", run_name="__main__")
        elif action == "tests":
            sys.argv = ["unittest", "discover", "-s", str(ROOT / "tests"), "-p", "test_*.py", "-v"] + remaining
            runpy.run_module("unittest", run_name="__main__")
        else:
            target = ROOT / "scripts" / ("install-local.py" if action == "setup" else "check-local.py")
            sys.argv = [str(target)] + remaining
            runpy.run_path(str(target), run_name="__main__")
        return 0
    except KeyboardInterrupt:
        print("\nОстановлено. Повтори запуск, когда будет удобно.", file=sys.stderr)
        return 130
    except (OSError, ValueError) as error:
        print("\nНе удалось выполнить действие: " + str(error), file=sys.stderr)
        return 1
    finally:
        sys.argv = previous_argv
        sys.path[:] = previous_path


if __name__ == "__main__":
    raise SystemExit(main())
