"""Portable Ollama runtime. No cloud inference or system-wide configuration."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time
from typing import Callable, Iterator
import urllib.error
import urllib.request
import uuid
import zipfile


class RuntimeFailure(RuntimeError):
    """An actionable local runtime error."""


class NoLocalRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # The local API is never allowed to redirect a conversation elsewhere.
        raise RuntimeFailure("Локальный сервер предложил перенаправление. Запрос остановлен.")


class LocalRuntime:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.config = json.loads((self.root / "local-runtime.lock.json").read_text("utf-8"))
        self.home = self.root / ".local"
        self.executable = self.home / "ollama" / "ollama.exe"
        self.base_url = f"http://127.0.0.1:{int(self.config['port'])}"
        # A machine's HTTP proxy must never receive the local conversation.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoLocalRedirects())
        self._model_specs = {}

    def request(self, path: str, body: dict | None = None, timeout: float = 300):
        if not path.startswith("/api/"):
            raise ValueError("Only the local Ollama API is available")
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            return self.opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            detail = error.read(4096).decode("utf-8", errors="replace")
            raise RuntimeFailure(f"Локальная модель вернула ошибку {error.code}: {detail}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise RuntimeFailure(f"Не удалось связаться с локальной моделью: {error}") from error

    def json_request(self, path: str, body: dict | None = None, timeout: float = 300) -> dict:
        with self.request(path, body, timeout) as response:
            try:
                result = json.load(response)
            except (json.JSONDecodeError, UnicodeError, OSError) as error:
                raise RuntimeFailure("Локальный движок вернул некорректный ответ.") from error
        if not isinstance(result, dict):
            raise RuntimeFailure("Локальный движок вернул неожиданный формат ответа.")
        return result

    def available(self) -> bool:
        try:
            self._validate_server_version(self.json_request("/api/version", timeout=2))
            return True
        except RuntimeFailure:
            return False

    def _validate_server_version(self, data: dict) -> str:
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            raise RuntimeFailure("На локальном порту ответил сервер без версии Ollama.")
        expected = self.config.get("runtime", {}).get("version")
        if expected and version != expected:
            raise RuntimeFailure(
                f"На локальном порту работает Ollama {version}; проект ожидает {expected}. "
                "Освободи порт проекта или запусти установленную в проекте версию."
            )
        return version

    def diagnostics(self) -> dict:
        result = {
            "runtime_installed": self.executable.is_file(),
            "server_running": False,
            "server_compatible": False,
            "model_present": False,
            "ready": False,
            "model": self.config["model"]["name"],
            "endpoint": self.base_url,
            "expected_runtime_version": self.config.get("runtime", {}).get("version"),
            "cloud_fallback": False,
        }
        try:
            version = self.json_request("/api/version", timeout=2)
            result["server_running"] = True
            result["runtime_version"] = version.get("version")
            self._validate_server_version(version)
            result["server_compatible"] = True
            result["model_present"] = self.model_present()
            result["ready"] = result["model_present"]
            if not result["ready"]:
                result["error"] = "Нужная модель ещё не загружена. Запусти SETUP_LOCAL.cmd."
        except RuntimeFailure as error:
            result["error"] = str(error)
        return result

    def install(self, progress: Callable[[str], None] = print) -> None:
        spec = self.config["runtime"]
        downloads = self.home / "downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        archive = downloads / f"ollama-{spec['version']}-windows-amd64.zip"
        partial = archive.with_suffix(".zip.part")
        if not archive.exists():
            offset = partial.stat().st_size if partial.exists() else 0
            headers = {"User-Agent": "Local-AI-Mentor/0.1"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            request = urllib.request.Request(spec["url"], headers=headers)
            progress(f"Загружаю Ollama {spec['version']} в папку проекта…")
            with urllib.request.urlopen(request, timeout=60) as response:
                append = offset > 0 and response.status == 206
                if not append:
                    offset = 0
                received = offset
                next_notice = received + 64 * 1024 * 1024
                with partial.open("ab" if append else "wb") as target:
                    while chunk := response.read(1024 * 1024):
                        target.write(chunk)
                        received += len(chunk)
                        if received >= next_notice:
                            progress(f"Ollama: {received / 1024**2:.0f} / {spec['size'] / 1024**2:.0f} МБ")
                            next_notice = received + 64 * 1024 * 1024
            if partial.stat().st_size != spec["size"]:
                raise RuntimeFailure("Архив загрузился не полностью. Повторный запуск продолжит загрузку.")
            partial.replace(archive)
        progress("Проверяю SHA-256 загруженного архива…")
        with archive.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != spec["sha256"]:
            damaged = archive.with_name(f"{archive.name}.invalid-{uuid.uuid4().hex[:12]}")
            archive.replace(damaged)
            raise RuntimeFailure(
                "Контрольная сумма архива не совпала. "
                f"Повреждённый файл сохранён как {damaged.name}. "
                "Повторный запуск SETUP_LOCAL.cmd загрузит архив заново."
            )
        destination = self.executable.parent
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as package:
            for item in package.infolist():
                resolved = (destination / item.filename).resolve()
                if not resolved.is_relative_to(destination.resolve()):
                    raise RuntimeFailure("В архиве обнаружен путь за пределами каталога установки.")
            package.extractall(destination)
        if not self.executable.is_file():
            raise RuntimeFailure("В архиве не найден ollama.exe.")
        (self.home / "runtime-verified.json").write_text(
            json.dumps({"version": spec["version"], "sha256": digest}, indent=2), "utf-8"
        )
        progress("Переносимый движок установлен в проекте.")

    def start(self, progress: Callable[[str], None] = print) -> None:
        try:
            version = self.json_request("/api/version", timeout=2)
        except RuntimeFailure:
            pass
        else:
            self._validate_server_version(version)
            return
        if not self.executable.is_file():
            raise RuntimeFailure("Локальный движок ещё не установлен. Запусти SETUP_LOCAL.cmd.")
        self.home.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "OLLAMA_HOST": f"127.0.0.1:{int(self.config['port'])}",
            "OLLAMA_MODELS": str(self.home / "models"),
            "OLLAMA_NO_CLOUD": "1",
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_CONTEXT_LENGTH": str(self.config["context_length"]),
            "OLLAMA_KEEP_ALIVE": "5m",
        })
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        progress("Запускаю локальную модель…")
        with (self.home / "server.log").open("ab") as log:
            process = subprocess.Popen(
                [str(self.executable), "serve"], cwd=self.home, env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags,
            )
        for _ in range(60):
            if self.available():
                (self.home / "server-process.json").write_text(
                    json.dumps({"pid": process.pid, "port": self.config["port"]}), "utf-8"
                )
                return
            if process.poll() is not None:
                raise RuntimeFailure("Движок завершился при запуске. Подробности в .local/server.log.")
            time.sleep(0.5)
        raise RuntimeFailure("Движок не успел запуститься. Подробности в .local/server.log.")

    def model_present(self) -> bool:
        data = self.json_request("/api/tags", timeout=5)
        models = data.get("models")
        if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
            raise RuntimeFailure("Локальный движок вернул некорректный список моделей.")
        return any(item.get("name") == self.config["model"]["name"] for item in models)

    def pull_model(self, progress: Callable[[str], None] = print) -> None:
        model = self.config["model"]["name"]
        previous = ""
        completed = False
        last_notice = 0.0
        with self.request("/api/pull", {"model": model, "stream": True}, timeout=120) as response:
            for line in response:
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeFailure(chunk["error"])
                status = chunk.get("status", "")
                completed = status == "success"
                now = time.monotonic()
                if status != previous or now - last_notice >= 5:
                    suffix = ""
                    if chunk.get("total"):
                        suffix = f" {chunk.get('completed', 0) / chunk['total']:.0%}"
                    progress(f"Модель: {status}{suffix}")
                    previous, last_notice = status, now
        if not completed or not self.model_present():
            raise RuntimeFailure("Загрузка модели не завершилась. Повтори SETUP_LOCAL.cmd для продолжения.")

    def chat(self, messages: list[dict], *, stream: bool = True, **overrides) -> Iterator[dict]:
        model_name = self.config['model']['name']
        if model_name not in self._model_specs:
            self._model_specs[model_name] = self.json_request('/api/show', {'model': model_name})
        model_spec = self._model_specs[model_name]
        thinking = model_spec.get('thinking', {})
        supported_thinking = thinking.get('values', []) if isinstance(thinking, dict) else []
        # Some registry templates only accept thinking=true. Sending false then
        # puts their trace in message.content instead of message.thinking.
        think_value = False if False in supported_thinking else (True if True in supported_thinking else None)
        request_messages = [dict(message) for message in messages]
        family = model_spec.get('details', {}).get('family', '')
        if family == 'qwen3' and False not in supported_thinking:
            for message in reversed(request_messages):
                if message.get('role') == 'user':
                    message['content'] += '\n/no_think'
                    break
        body = {
            "model": self.config["model"]["name"],
            "messages": request_messages,
            "stream": stream,
            "think": think_value,
            "keep_alive": "5m",
            "options": {
                "num_ctx": self.config["context_length"],
                "num_predict": self.config["response_tokens"],
                "temperature": self.config["temperature"],
            },
        }
        if 'presence_penalty' in self.config:
            penalty = self.config['presence_penalty']
            if type(penalty) not in (int, float) or not math.isfinite(penalty) or abs(penalty) > 2:
                raise ValueError('presence_penalty должен быть конечным числом от -2 до 2.')
            body['options']['presence_penalty'] = penalty
        body.update(overrides)
        try:
            with self.request("/api/chat", body, timeout=600) as response:
                if stream:
                    for line in response:
                        if not line.strip():
                            continue
                        event = self._chat_event(json.loads(line))
                        yield event
                        if event.get("done") is True:
                            break
                else:
                    yield self._chat_event(json.load(response))
        except (json.JSONDecodeError, UnicodeError) as error:
            raise RuntimeFailure("Локальный движок вернул некорректный JSON. Незавершённый ответ не сохранён.") from error
        except OSError as error:
            raise RuntimeFailure("Связь с локальной моделью оборвалась. Незавершённый ответ не сохранён.") from error

    @staticmethod
    def _chat_event(event: object) -> dict:
        if not isinstance(event, dict):
            raise RuntimeFailure("Локальная модель вернула неожиданный формат ответа.")
        if event.get("error"):
            raise RuntimeFailure(str(event["error"]))
        message = event.get("message", {})
        if not isinstance(message, dict) or not isinstance(message.get("content", ""), str):
            raise RuntimeFailure("Локальная модель вернула некорректный текст ответа.")
        if "done" in event and not isinstance(event["done"], bool):
            raise RuntimeFailure("Локальная модель вернула некорректный признак завершения.")
        for key in ("prompt_eval_count", "eval_count", "eval_duration"):
            if key in event and (type(event[key]) is not int or event[key] < 0):
                raise RuntimeFailure("Локальная модель вернула некорректную статистику ответа.")
        return event
