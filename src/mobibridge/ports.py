"""The four capabilities MobiBridge connects to. Adapters implement these.

Interfaces are named after what they do, not which product provides them, so
the same caller works against the O-RAN SC RIC, OAI, OCUDU or the simulator.
Filtering, paging and safety checks live above this layer (see `ops`), which
keeps adapters small.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from .models import (
    ActionResult,
    BSFlow,
    ConfigCheck,
    CpEvent,
    CpNode,
    CpStream,
    Event,
    KpmNode,
    KpmRecord,
    RanConfig,
    RanHealth,
    ScoredTechnique,
    ServiceStatus,
    Technique,
    UeContext,
    UEFlow,
    XAppSpec,
)


@runtime_checkable
class TelemetryStore(Protocol):
    """Read-only access to RIC telemetry (O-RAN SC: the SDL database)."""

    def ue_flows(self, indexes: Sequence[int] | None = None) -> list[UEFlow]:
        """UE MobiFlow records, optionally only those with the given msg_ids."""
        ...

    def bs_flows(self) -> list[BSFlow]: ...

    def events(self) -> list[Event]:
        """Events from all detection xApps (the `active` flag is set by the caller)."""
        ...


@runtime_checkable
class ControlPlaneStore(Protocol):
    """Read-only E2SM-CP control-plane telemetry (O-RAN SC: the SDL namespace `E2SM-CP`)."""

    def nodes(self) -> list[CpNode]:
        """E2 nodes with a control-plane subscription, then those that only left data
        behind (their `status` is None)."""
        ...

    def stream(self, me_id: str) -> CpStream | None: ...

    def events(self, me_id: str, first: int, last: int) -> list[CpEvent]:
        """Events with index first..last, oldest first. Deleted ones are skipped."""
        ...

    def ue_contexts(self, me_id: str) -> list[UeContext]: ...

    def ue_events(self, me_id: str, ran_ue_id: str, limit: int) -> list[CpEvent]:
        """The first `limit` events of one UE, oldest first. Deleted ones are skipped."""
        ...


@runtime_checkable
class KpmStore(Protocol):
    """Read-only E2SM-KPM measurements (O-RAN SC: the SDL namespace `E2SM-KPM`)."""

    def nodes(self) -> list[KpmNode]:
        """E2 nodes with a KPM subscription, then those that only left records behind
        (their `status` is None)."""
        ...

    def node(self, me_id: str) -> KpmNode | None: ...

    def latest(self, me_id: str) -> KpmRecord | None: ...

    def record_times(self, me_id: str) -> list[int]:
        """Start times (ms) of the records kept, oldest first."""
        ...

    def records(self, me_id: str, times: list[int]) -> list[KpmRecord]:
        """The records that start at these times, oldest first. Deleted ones are skipped."""
        ...


@runtime_checkable
class XAppManager(Protocol):
    """xApp lifecycle on the near-RT RIC."""

    def catalog(self) -> list[XAppSpec]: ...

    def services(self) -> list[ServiceStatus]:
        """RIC platform services and xApps with their pod state."""
        ...

    def build(self, name: str) -> ActionResult: ...

    def deploy(self, name: str) -> ActionResult: ...

    def undeploy(self, name: str) -> ActionResult: ...


@runtime_checkable
class RanController(Protocol):
    """Configuration and lifecycle of one RAN function (e.g. a gNB-CU)."""

    target: str

    def get_config(self) -> RanConfig: ...

    def check_config(self, text: str) -> ConfigCheck:
        """Validate a proposed config and diff it against the current one. No side effects."""
        ...

    def apply_config(self, text: str, expected_version: str) -> RanConfig:
        """Replace the config. Fails if the current version is not `expected_version`
        (someone else changed it) or the text is invalid. Keeps the previous config
        so `rollback` can restore it. Does not restart the RAN."""
        ...

    def rollback(self) -> RanConfig:
        """Restore the config from before the last `apply_config`."""
        ...

    def restart(self) -> ActionResult: ...

    def health(self) -> RanHealth: ...


@runtime_checkable
class ThreatKnowledge(Protocol):
    """Environment-agnostic security knowledge (MITRE FiGHT)."""

    def technique(self, technique_id: str) -> Technique | None: ...

    def search(self, text: str, top_k: int = 5) -> list[ScoredTechnique]: ...

    def all(self) -> list[Technique]: ...


class ConflictError(RuntimeError):
    """The target changed since it was read (e.g. config version mismatch)."""


class NotConfiguredError(RuntimeError):
    """The capability is not set up in this profile (e.g. no RAN adapter)."""
