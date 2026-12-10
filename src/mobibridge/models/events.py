"""Security events reported by the detection xApps (MobieXpert, MobiWatch)."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from .mobiflow import RecordError


class Event(BaseModel):
    """A security event detected by an xApp for one UE in one cell."""

    model_config = ConfigDict(frozen=True)

    source: str = Field(description='Detecting xApp, e.g. "MobieXpert" or "MobiWatch_lstm_v2"')
    source_id: int | None = Field(
        default=None, description="ID assigned by the xApp (MobieXpert only)"
    )
    name: str = Field(description='Event type, e.g. "RRC Null Cipher"')
    cell_id: int = Field(description="Affected NR cell ID")
    ue_id: int = Field(description="Affected UE ID (gNB-DU UE F1AP ID)")
    timestamp: int = Field(description="Detection time, Unix epoch seconds")
    severity: str = Field(description='"Critical" or "Warning"')
    description: str = Field(description="Human-readable explanation")
    mobiflow_index: str | None = Field(
        default=None,
        description="UE MobiFlow msg_id values the detection is based on (MobiWatch only)",
    )
    active: bool = Field(
        default=True,
        description="False when the affected UE is no longer connected to a live cell",
    )

    @property
    def flow_indexes(self) -> list[int]:
        """`mobiflow_index` as integers ("47,48" and "[[43, 44]]" both work)."""
        return [int(n) for n in re.findall(r"\d+", self.mobiflow_index or "")]

    @classmethod
    def parse_mobiexpert(cls, record: str) -> Event:
        # id;name;cell;timestamp;ue;description;severity
        parts = record.strip().split(";")
        if len(parts) != 7:
            raise RecordError(f"not a MobieXpert event: {record[:80]!r}")
        source_id, name, cell, ts, ue, description, severity = parts
        return cls(
            source="MobieXpert",
            source_id=int(source_id),
            name=name,
            cell_id=int(cell),
            ue_id=int(ue),
            timestamp=int(ts),
            severity=severity,
            description=description,
        )

    @classmethod
    def parse_mobiwatch(cls, record: str) -> Event:
        # model;name;cell;ue;timestamp;flow indexes;description
        parts = record.strip().split(";")
        if len(parts) != 7:
            raise RecordError(f"not a MobiWatch event: {record[:80]!r}")
        model, name, cell, ue, ts, indexes, description = parts
        return cls(
            source=f"MobiWatch_{model}",
            name=name,
            cell_id=int(cell),
            ue_id=int(ue),
            timestamp=int(ts),
            severity="Warning",  # MobiWatch does not report a severity yet
            description=description,
            mobiflow_index=indexes,
        )
