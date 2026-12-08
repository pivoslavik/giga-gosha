import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from .exceptions import NoSavedSessionError, SessionError
from .models import Account


class SnapshotStore:
    def __init__(self, root: Path) -> None:
        if root.is_symlink():
            raise SessionError("Snapshot directory must not be a symlink")
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        root.chmod(0o700)
        self._root = root

    def save(self, account: Account, state: dict) -> str:
        directory = self._directory(account=account)
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        self._sync(self._root)
        reference = uuid.uuid4().hex
        target = directory / f"{reference}.json"
        descriptor, temporary = tempfile.mkstemp(
            prefix=".snapshot-",
            dir=directory,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump(state, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
            self._sync(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return reference

    def _directory(self, account: Account) -> Path:
        identity = f"{account.user_id}:{account.source.value}"
        key = hashlib.sha256(identity.encode()).hexdigest()
        directory = self._root / key
        if directory.is_symlink():
            raise SessionError("Account directory must not be a symlink")
        return directory

    @staticmethod
    def _sync(directory: Path) -> None:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def load(self, account: Account, reference: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{32}", reference):
            raise NoSavedSessionError("Invalid snapshot reference")
        path = self._directory(account) / f"{reference}.json"
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, encoding="utf-8") as file:
                state = json.load(file)
        except FileNotFoundError:
            raise NoSavedSessionError("Snapshot file not found") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise NoSavedSessionError("Snapshot file is damaged") from None
        if not isinstance(state, dict):
            raise NoSavedSessionError("Invalid snapshot format")
        return state

    def delete_all(self, account: Account) -> None:
        directory = self._directory(account)
        if directory.exists():
            shutil.rmtree(directory)
            self._sync(self._root)

    def list_files(self, account: Account) -> list[str]:
        directory = self._directory(account)
        if not directory.exists():
            return []
        return [
            path.name
            for path in directory.iterdir()
            if path.name.endswith(".json") or path.name.startswith(".snapshot-")
        ]

    def delete_files(self, account: Account, names: list[str]) -> None:
        directory = self._directory(account)
        for name in names:
            if Path(name).name != name or not (
                name.endswith(".json") or name.startswith(".snapshot-")
            ):
                raise SessionError("Invalid snapshot filename")
            (directory / name).unlink(missing_ok=True)
        if directory.exists():
            self._sync(directory)
