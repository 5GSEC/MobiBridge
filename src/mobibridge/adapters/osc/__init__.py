"""O-RAN SC near-RT RIC adapters. Planned; see the README roadmap.

- OscTelemetryStore: read SDL directly from the dbaas Redis service (redis-py),
  replacing `kubectl exec ... sdlcli get`. SDL stores keys as "{<namespace>},<key>";
  confirm against the cluster before switching over.
- OscXAppManager: pod state via the Kubernetes API (label selectors, not
  `kubectl get pods | grep`); build/deploy as jobs with logs, using argument lists,
  timeouts and exit codes instead of shell strings and os.chdir.
"""

from __future__ import annotations

from collections.abc import Sequence

from ...config import OscSettings
from ...models import ActionResult, BSFlow, Event, ServiceStatus, UEFlow, XAppSpec

PLANNED = "the O-RAN SC adapter is not implemented yet (use the 'sim' profile)"


class OscTelemetryStore:
    def __init__(self, settings: OscSettings):
        self.settings = settings

    def ue_flows(self, indexes: Sequence[int] | None = None) -> list[UEFlow]:
        raise NotImplementedError(PLANNED)

    def bs_flows(self) -> list[BSFlow]:
        raise NotImplementedError(PLANNED)

    def events(self) -> list[Event]:
        raise NotImplementedError(PLANNED)


class OscXAppManager:
    def __init__(self, settings: OscSettings, catalog: list[XAppSpec], xapp_root):
        self.settings = settings
        self._catalog = catalog
        self.xapp_root = xapp_root

    def catalog(self) -> list[XAppSpec]:
        return list(self._catalog)

    def services(self) -> list[ServiceStatus]:
        raise NotImplementedError(PLANNED)

    def build(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)

    def deploy(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)

    def undeploy(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)
