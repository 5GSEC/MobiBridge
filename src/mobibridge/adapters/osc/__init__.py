"""O-RAN SC near-RT RIC adapters. In progress; see the README roadmap.

- OscControlPlaneStore: E2SM-CP control-plane telemetry read directly from the
  dbaas Redis service (redis-py), replacing `kubectl exec ... sdlcli get` (done,
  see sdl.py).
- OscKpmStore: E2SM-KPM measurements from the same reader (done, see sdl.py).
- OscTelemetryStore: the legacy MobiFlow namespaces (ue_mobiflow, bs_mobiflow) and
  xApp events (planned, same reader).
- OscXAppManager: pod state via the Kubernetes API (done, see xapps.py);
  build/deploy as jobs with logs, using argument lists, timeouts and exit codes
  instead of shell strings and os.chdir (planned).
"""

from __future__ import annotations

from collections.abc import Sequence

from ...config import OscSettings
from ...models import BSFlow, Event, UEFlow
from .kube import KubeError
from .sdl import OscControlPlaneStore, OscKpmStore, SdlError
from .xapps import OscXAppManager

PLANNED = "the O-RAN SC telemetry adapter is not implemented yet (use the 'sim' profile)"


class OscTelemetryStore:
    def __init__(self, settings: OscSettings):
        self.settings = settings

    def ue_flows(self, indexes: Sequence[int] | None = None) -> list[UEFlow]:
        raise NotImplementedError(PLANNED)

    def bs_flows(self) -> list[BSFlow]:
        raise NotImplementedError(PLANNED)

    def events(self) -> list[Event]:
        raise NotImplementedError(PLANNED)


__all__ = [
    "KubeError",
    "OscControlPlaneStore",
    "OscKpmStore",
    "OscTelemetryStore",
    "OscXAppManager",
    "SdlError",
]
