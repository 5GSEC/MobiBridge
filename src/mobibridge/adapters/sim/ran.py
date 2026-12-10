from __future__ import annotations

from pathlib import Path

from ...models import ActionResult, RanHealth
from ..ranconfig import ConfigHistory
from .telemetry import data_dir


class SimRanController(ConfigHistory):
    """A gNB-CU whose config lives in memory, starting from the bundled sample."""

    def __init__(self, directory: Path | None = None, target: str = "gnb-cu"):
        self.target = target
        self._text = (data_dir(directory) / "gnb-cu.conf").read_text(encoding="utf-8")
        self._backups: list[str] = []
        self.restarts = 0

    def _read(self) -> str:
        return self._text

    def _write(self, text: str) -> None:
        self._text = text

    def _push_backup(self, text: str) -> None:
        self._backups.append(text)

    def _pop_backup(self) -> str | None:
        return self._backups.pop() if self._backups else None

    def restart(self) -> ActionResult:
        self.restarts += 1
        return ActionResult(ok=True, message=f"{self.target} restarted (simulated)")

    def health(self) -> RanHealth:
        return RanHealth(target=self.target, running=True, detail="simulated")
