from __future__ import annotations

from collections.abc import Sequence
from importlib import resources
from pathlib import Path

from ...models import BSFlow, Event, UEFlow


def data_dir(custom: Path | None = None) -> Path:
    return Path(custom) if custom else Path(str(resources.files(__package__) / "data"))


def read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class SimTelemetryStore:
    """Telemetry from CSV files; re-read on every call so edits show up live."""

    def __init__(self, directory: Path | None = None):
        self.directory = data_dir(directory)

    def ue_flows(self, indexes: Sequence[int] | None = None) -> list[UEFlow]:
        flows = [UEFlow.parse(r) for r in read_lines(self.directory / "ue_mobiflow.csv")]
        if indexes is not None:
            wanted = set(indexes)
            flows = [f for f in flows if f.msg_id in wanted]
        return flows

    def bs_flows(self) -> list[BSFlow]:
        return [BSFlow.parse(r) for r in read_lines(self.directory / "bs_mobiflow.csv")]

    def events(self) -> list[Event]:
        return [
            *(
                Event.parse_mobiexpert(r)
                for r in read_lines(self.directory / "mobiexpert_events.csv")
            ),
            *(
                Event.parse_mobiwatch(r)
                for r in read_lines(self.directory / "mobiwatch_events.csv")
            ),
        ]
