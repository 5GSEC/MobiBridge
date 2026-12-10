from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class AuditRecord(BaseModel):
    time: float
    actor: str
    operation: str
    risk: str
    args: dict[str, Any]
    ok: bool
    result: str | None = None
    error: str | None = None
    approval_id: str | None = None
    approved_by: str | None = None


class AuditLog:
    """Keeps recent records in memory and appends each one to a JSON-lines file if given."""

    def __init__(self, path: Path | None = None, keep: int = 1000):
        self.path = Path(path) if path else None
        self._recent: deque[AuditRecord] = deque(maxlen=keep)
        self._lock = threading.Lock()

    def record(self, **fields: Any) -> AuditRecord:
        rec = AuditRecord(time=time.time(), **fields)
        with self._lock:
            self._recent.append(rec)
            if self.path:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec.model_dump(), default=str) + "\n")
        return rec

    def recent(self, n: int = 50) -> list[AuditRecord]:
        with self._lock:
            return list(self._recent)[-n:]
