"""Helpers shared by RAN adapters: validation, diffs, and file-backed configs."""

from __future__ import annotations

import difflib
import os
import tempfile
import time
from pathlib import Path

from ..models import ConfigCheck, RanConfig, config_version
from ..ports import ConflictError


class InvalidConfigError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def libconfig_problems(text: str) -> list[str]:
    """Cheap structural checks for OAI's libconfig syntax.

    Catches the mistakes an edit most often introduces (truncation, unbalanced
    brackets or quotes). It is not a full parser: the CU still validates on start.
    """
    if not text.strip():
        return ["config is empty"]
    problems: list[str] = []
    stack: list[tuple[str, int]] = []
    pairs = {")": "(", "}": "{", "]": "["}
    for lineno, line in enumerate(text.splitlines(), start=1):
        in_string = False
        i = 0
        while i < len(line):
            ch = line[i]
            if in_string:
                if ch == "\\":
                    i += 1
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "#" or line.startswith("//", i):
                break
            elif ch in "({[":
                stack.append((ch, lineno))
            elif ch in ")}]":
                if not stack or stack[-1][0] != pairs[ch]:
                    problems.append(f"line {lineno}: unexpected '{ch}'")
                else:
                    stack.pop()
            i += 1
        if in_string:
            problems.append(f"line {lineno}: unterminated string")
    problems += [f"line {lineno}: '{ch}' is never closed" for ch, lineno in stack]
    return problems


def check_against(current: RanConfig, text: str, problems: list[str]) -> ConfigCheck:
    diff = "".join(
        difflib.unified_diff(
            current.text.splitlines(keepends=True),
            text.splitlines(keepends=True),
            fromfile="current",
            tofile="proposed",
        )
    )
    return ConfigCheck(
        valid=not problems, problems=problems, diff=diff, current_version=current.version
    )


class ConfigHistory:
    """Validated, versioned config replacement with rollback, for one text config.

    Subclasses decide where the text lives (memory, a local file, ...).
    """

    target: str
    format: str = "oai-libconfig"

    def _read(self) -> str:
        raise NotImplementedError

    def _write(self, text: str) -> None:
        raise NotImplementedError

    def _push_backup(self, text: str) -> None:
        raise NotImplementedError

    def _pop_backup(self) -> str | None:
        raise NotImplementedError

    def problems(self, text: str) -> list[str]:
        return libconfig_problems(text)

    def get_config(self) -> RanConfig:
        text = self._read()
        return RanConfig(
            target=self.target, format=self.format, text=text, version=config_version(text)
        )

    def check_config(self, text: str) -> ConfigCheck:
        return check_against(self.get_config(), text, self.problems(text))

    def apply_config(self, text: str, expected_version: str) -> RanConfig:
        current = self.get_config()
        if current.version != expected_version:
            raise ConflictError(
                f"{self.target} config changed (now {current.version}, expected "
                f"{expected_version}); read it again before applying"
            )
        if problems := self.problems(text):
            raise InvalidConfigError(problems)
        self._push_backup(current.text)
        self._write(text)
        return self.get_config()

    def rollback(self) -> RanConfig:
        previous = self._pop_backup()
        if previous is None:
            raise ConflictError(f"no earlier {self.target} config to roll back to")
        self._write(previous)
        return self.get_config()


class FileConfig(ConfigHistory):
    """Config in a local file. Backups go to `<file>.history/`, newest last."""

    def __init__(self, target: str, path: Path):
        self.target = target
        self.path = Path(path)
        self.history_dir = self.path.with_name(self.path.name + ".history")

    def _read(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def _write(self, text: str) -> None:
        # Write to a temp file and rename, so a crash never leaves half a config.
        mode = self.path.stat().st_mode if self.path.exists() else None
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _push_backup(self, text: str) -> None:
        self.history_dir.mkdir(exist_ok=True)
        name = f"{time.strftime('%Y%m%dT%H%M%S')}-{time.time_ns() % 10**9:09d}.conf"
        (self.history_dir / name).write_text(text, encoding="utf-8")

    def _pop_backup(self) -> str | None:
        backups = sorted(self.history_dir.glob("*.conf")) if self.history_dir.exists() else []
        if not backups:
            return None
        text = backups[-1].read_text(encoding="utf-8")
        backups[-1].unlink()
        return text
