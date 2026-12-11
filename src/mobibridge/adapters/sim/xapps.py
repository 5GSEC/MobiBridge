from __future__ import annotations

from pathlib import Path

from ...models import DEFAULT_XAPPS, ActionResult, ServiceStatus, XAppSpec, XAppState
from .telemetry import data_dir, read_lines

PLATFORM_NAMES = {"ricplt-e2mgr": "E2 Manager"}

POD_STATES = {
    "Running": XAppState.RUNNING,
    "Pending": XAppState.PENDING,
    "ContainerCreating": XAppState.PENDING,
    "Error": XAppState.FAILED,
    "CrashLoopBackOff": XAppState.FAILED,
}


def resolve(catalog: list[XAppSpec], name: str) -> XAppSpec | None:
    """Accept the short name ("MobieXpert") or the display name ("MobieXpert xApp")."""
    for spec in catalog:
        if name in (spec.name, spec.display_name):
            return spec
    return None


def parse_service_line(line: str, catalog: list[XAppSpec]) -> ServiceStatus:
    """'<prefix>:<pod>;<ready>;<status>;<restarts>;<age>' (kubectl get pods columns)."""
    head, _, rest = line.strip().partition(";")
    prefix, _, pod = head.partition(":")
    ready, status, restarts, age = ([*rest.split(";"), "", "", "", ""])[:4]
    prefix, pod = prefix.strip(), pod.strip()
    spec = next((s for s in catalog if s.pod_prefix == prefix), None)
    name = spec.display_name if spec else PLATFORM_NAMES.get(prefix, prefix)
    return ServiceStatus(
        name=name,
        state=POD_STATES.get(status.strip(), XAppState.UNKNOWN),
        reason=status.strip() or None,
        pod=pod or None,
        ready=ready.strip() or None,
        restarts=int(restarts) if restarts.strip().isdigit() else None,
        age=age.strip() or None,
    )


class SimXAppManager:
    """Pretends to build and deploy xApps; state lives in memory."""

    def __init__(self, directory: Path | None = None, catalog: list[XAppSpec] | None = None):
        self._catalog = catalog or list(DEFAULT_XAPPS)
        lines = read_lines(data_dir(directory) / "services.csv")
        self._services = {
            s.name: s for s in (parse_service_line(line, self._catalog) for line in lines)
        }
        self.built: set[str] = set()

    def catalog(self) -> list[XAppSpec]:
        return list(self._catalog)

    def services(self) -> list[ServiceStatus]:
        listed = list(self._services.values())
        missing = [
            ServiceStatus(name=s.display_name, state=XAppState.NOT_DEPLOYED)
            for s in self._catalog
            if s.display_name not in self._services
        ]
        return listed + missing

    def build(self, name: str) -> ActionResult:
        spec = resolve(self._catalog, name)
        if spec is None:
            return ActionResult(ok=False, message=f"Unknown xApp: {name}")
        self.built.add(spec.name)
        return ActionResult(ok=True, message=f"{spec.display_name} built (simulated)")

    def deploy(self, name: str) -> ActionResult:
        spec = resolve(self._catalog, name)
        if spec is None:
            return ActionResult(ok=False, message=f"Unknown xApp: {name}")
        self._services[spec.display_name] = ServiceStatus(
            name=spec.display_name,
            state=XAppState.RUNNING,
            reason="Running",
            pod=f"ricxapp-{spec.pod_prefix}-sim",
            ready="1/1",
            restarts=0,
            age="0s",
        )
        return ActionResult(ok=True, message=f"{spec.display_name} is deployed successfully")

    def undeploy(self, name: str) -> ActionResult:
        spec = resolve(self._catalog, name)
        if spec is None:
            return ActionResult(ok=False, message=f"Unknown xApp: {name}")
        self._services.pop(spec.display_name, None)
        return ActionResult(ok=True, message=f"{spec.display_name} is undeployed successfully")
