"""Download the pinned portable runtime; model downloads are optional."""

import argparse
import errno
import json
from pathlib import Path
import runpy
import sys
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mentor_local.runtime import LocalRuntime, RuntimeFailure


def verified_runtime_present(runtime):
    marker = runtime.home / 'runtime-verified.json'
    if not runtime.executable.is_file() or not marker.is_file():
        return False
    try:
        verified = json.loads(marker.read_text('utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    expected = runtime.config['runtime']
    return verified.get('version') == expected['version'] and verified.get('sha256') == expected['sha256']


def ensure_model(runtime, builder):
    if runtime.model_present():
        return
    desired = runtime.config['model']
    base = desired.get('base_model')
    if base:
        runtime.config['model'] = {**desired, 'name': base}
        try:
            if not runtime.model_present():
                runtime.pull_model()
        finally:
            runtime.config['model'] = desired
        created = builder(base, expected_digest=desired.get('base_weights_sha256'))
        if created != desired['name'] or not runtime.model_present():
            raise RuntimeFailure('Текстовый вариант не подготовлен. Исходная модель сохранена; повтори SETUP_LOCAL.cmd.')
    else:
        runtime.pull_model()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-only", action="store_true")
    args = parser.parse_args()
    print("Подготовка локального наставника. Нужен интернет и свободное место для движка и модели.", flush=True)
    runtime = LocalRuntime(ROOT)
    if not verified_runtime_present(runtime):
        runtime.install()
    if not args.runtime_only:
        runtime.start()
        builder = runpy.run_path(str(ROOT / 'scripts' / 'build-text-model.py'))['build_text_model']
        ensure_model(runtime, builder)
        installed = next(item for item in runtime.json_request('/api/tags')['models'] if item['name'] == runtime.config['model']['name'])
        (runtime.home / 'installed-model.json').write_text(json.dumps(installed, ensure_ascii=False, indent=2), 'utf-8')
        print("Готово. Локальная модель загружена. Для диалога используй START_LOCAL.cmd.")
    else:
        print("Движок подготовлен. Модель не загружалась: для полной подготовки повтори SETUP_LOCAL.cmd без --runtime-only.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nПодготовка остановлена. Повторный запуск использует уже загруженные данные.", file=sys.stderr)
        raise SystemExit(130)
    except (urllib.error.URLError, TimeoutError) as error:
        print("\nНе удалось скачать файлы. Проверь соединение и доступ к источнику, затем повтори SETUP_LOCAL.cmd. " + str(error), file=sys.stderr)
        raise SystemExit(1)
    except OSError as error:
        message = "Недостаточно места на диске. Освободи место и повтори SETUP_LOCAL.cmd." if error.errno == errno.ENOSPC else "Не удалось записать файлы. Проверь доступ к папке проекта. " + str(error)
        print("\n" + message, file=sys.stderr)
        raise SystemExit(1)
    except (RuntimeFailure, ValueError) as error:
        print("\nПодготовка не завершена: " + str(error), file=sys.stderr)
        raise SystemExit(1)
