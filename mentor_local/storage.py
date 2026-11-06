"""Small atomic conversation store; never rewrites the user's learning profile."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import uuid


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fresh_session(session_id: str) -> dict:
    return {
        "version": 1,
        "id": session_id,
        "created_at": timestamp(),
        "updated_at": timestamp(),
        "lesson": 1,
        "messages": [],
        "checkpoint": None,
    }


def validate_session(data: object, session_id: str) -> None:
    """Reject broken history before the UI or the model consumes it."""
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Неизвестный формат истории. Исходный файл оставлен без изменений.")
    if (
        data.get("id") != session_id
        or type(data.get("lesson")) is not int
        or data["lesson"] not in range(1, 9)
    ):
        raise ValueError("Повреждены параметры диалога. История оставлена без изменений.")
    messages = data.get("messages")
    if not isinstance(messages, list) or len(messages) % 2:
        raise ValueError("Повреждён список сообщений. История оставлена без изменений.")
    for index, item in enumerate(messages):
        if (
            not isinstance(item, dict)
            or item.get("role") != ("user" if index % 2 == 0 else "assistant")
            or not isinstance(item.get("content"), str)
            or not item["content"].strip()
            or ('incomplete' in item and type(item['incomplete']) is not bool)
        ):
            raise ValueError("Повреждён список сообщений. История оставлена без изменений.")
    note = data.get("checkpoint")
    if note is not None and (
        not isinstance(note, dict)
        or any(not isinstance(note.get(key), str) for key in ("topic", "user_attempt_quote", "next_step"))
        or any(key in note and not isinstance(note[key], str) for key in ("source", "created_at"))
    ):
        raise ValueError("Повреждена заметка диалога. История оставлена без изменений.")


class SessionStore:
    def __init__(self, directory: Path, session_id: str = "main"):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", session_id):
            raise ValueError("Имя диалога: до 48 букв, цифр, дефисов и подчёркиваний.")
        if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", session_id, re.IGNORECASE):
            raise ValueError("Это имя зарезервировано Windows. Выбери другое имя диалога.")
        self.directory = directory.resolve()
        self.path = self.directory / f"{session_id}.json"
        self.session_id = session_id
        self.revision = None

    def _current_revision(self):
        return hashlib.sha256(self.path.read_bytes()).hexdigest() if self.path.exists() else None

    @contextmanager
    def _write_lock(self):
        """Serialize revision checks and replacements across cooperating processes.

        OS locks are released even if a process is interrupted or crashes. The small
        lock file stays in place so another process cannot lock a different inode.
        """
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / f".{self.session_id}.lock").open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                if handle.seek(0, os.SEEK_END) == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                acquire = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                release = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                acquire = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                release = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            try:
                acquire()
            except OSError as error:
                raise ValueError("Диалог сейчас сохраняется в другом окне. Повтори действие.") from error
            try:
                yield
            finally:
                handle.seek(0)
                release()

    def _check_revision(self) -> None:
        if self._current_revision() != self.revision:
            raise ValueError("Диалог изменён в другом окне. Перезапусти наставника, чтобы не затереть новые сообщения.")

    def load(self) -> dict:
        if not self.path.exists():
            self.revision = None
            return fresh_session(self.session_id)
        try:
            contents = self.path.read_bytes()
            data = json.loads(contents.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(
                f"Не удалось прочитать историю {self.path.name}. Файл оставлен без изменений."
            ) from error
        validate_session(data, self.session_id)
        self.revision = hashlib.sha256(contents).hexdigest()
        return data

    def save(self, state: dict) -> None:
        validate_session(state, self.session_id)
        updated = copy.deepcopy(state)
        updated["updated_at"] = timestamp()
        contents = (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with self._write_lock():
            self._check_revision()
            temporary = self.directory / f".{self.session_id}-{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("xb") as target:
                    target.write(contents)
                    target.flush()
                    os.fsync(target.fileno())
                temporary.replace(self.path)
                self.revision = hashlib.sha256(contents).hexdigest()
                state["updated_at"] = updated["updated_at"]
            finally:
                if temporary.exists():
                    temporary.unlink()

    def archive(self) -> Path | None:
        with self._write_lock():
            self._check_revision()
            if not self.path.exists():
                return None
            destination = self.directory / f"{self.session_id}-{uuid.uuid4().hex[:12]}.json"
            self.path.replace(destination)
            self.revision = None
            return destination


def initialize_memory(root: Path) -> None:
    """Copy missing templates only. Existing user files always win."""
    memory = root / "memory"
    memory.mkdir(exist_ok=True)
    for name in ("profile.md", "progress.md"):
        destination = memory / name
        if not destination.exists():
            source = root / "templates" / name
            content = source.read_text("utf-8")
            try:
                with destination.open("x", encoding="utf-8") as target:
                    target.write(content)
            except FileExistsError:
                pass
