"""Reuse downloaded Qwen3.5 text weights without its unused image projector."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mentor_local.runtime import LocalRuntime, RuntimeFailure


def build_text_model(source_model: str, progress=print, *, expected_digest=None) -> str:
    if source_model not in {'qwen3.5:4b', 'qwen3.5:9b'}:
        raise ValueError('Поддерживаются исходные qwen3.5:4b и qwen3.5:9b.')
    runtime = LocalRuntime(ROOT)
    runtime.start(progress)
    size = source_model.split(':')[1]
    manifest_path = runtime.home / 'models' / 'manifests' / 'registry.ollama.ai' / 'library' / 'qwen3.5' / size
    if not manifest_path.is_file():
        raise RuntimeFailure('Сначала загрузи исходную модель: ' + source_model)
    manifest = json.loads(manifest_path.read_text('utf-8'))
    models = [layer for layer in manifest['layers'] if layer['mediaType'] == 'application/vnd.ollama.image.model']
    projectors = [layer for layer in manifest['layers'] if layer['mediaType'] == 'application/vnd.ollama.image.projector']
    if len(models) != 1 or len(projectors) != 1:
        raise RuntimeFailure('Неожиданный состав исходной модели; вариант без проектора не создан.')
    if expected_digest is not None and models[0]['digest'] != expected_digest:
        raise RuntimeFailure('Веса исходной модели изменились относительно проверенной версии. Текстовый вариант не заменён.')
    specification = runtime.json_request('/api/show', {'model': source_model})
    original = specification.get('modelfile', '')
    projector_digest = projectors[0]['digest'].replace(':', '-')
    lines = original.splitlines()
    removed = [line for line in lines if line.startswith('FROM ') and projector_digest in line]
    if len(removed) != 1:
        raise RuntimeFailure('Не удалось однозначно выделить проектор. Исходный Modelfile не менялся.')
    text_specification = '\n'.join(line for line in lines if line not in removed) + '\n'
    weights_digest = models[0]['digest'].replace(':', '-')
    if not any(line.startswith('FROM ') and weights_digest in line for line in text_specification.splitlines()):
        raise RuntimeFailure('В спецификации не найден исходный файл текстовых весов.')
    target = f'ai-mentor-qwen35:{size}-text'
    modelfile = runtime.home / f'Modelfile-qwen35-{size}-text'
    modelfile.write_text(text_specification, 'utf-8')
    environment = dict(os.environ, OLLAMA_HOST=f'127.0.0.1:{runtime.config["port"]}')
    progress('Создаю текстовый вариант ' + target + ' из уже скачанных весов…')
    result = subprocess.run(
        [str(runtime.executable), 'create', target, '-f', str(modelfile)],
        env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace',
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if result.returncode:
        raise RuntimeFailure('Создание текстового варианта не завершилось: ' + result.stderr[-1500:])
    created = runtime.json_request('/api/show', {'model': target})
    if created.get('details', {}).get('family') != 'qwen35':
        raise RuntimeFailure('Неожиданный тип созданной модели; автоматический выбор не изменён.')
    record_path = runtime.home / 'text-models.json'
    records = json.loads(record_path.read_text('utf-8')) if record_path.is_file() else {}
    records[target] = {'source': source_model, 'text_weights': models[0]['digest'], 'removed_projector': projectors[0]['digest'], 'details': created.get('details'), 'thinking': created.get('thinking'), 'capabilities': created.get('capabilities')}
    record_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), 'utf-8')
    progress('Создан ' + target + '. Исходная модель и её веса сохранены.')
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', choices=['qwen3.5:4b', 'qwen3.5:9b'])
    args = parser.parse_args()
    build_text_model(args.source)
