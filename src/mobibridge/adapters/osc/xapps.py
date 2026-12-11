"""xApps and RIC platform services on the O-RAN SC near-RT RIC, via the Kubernetes API."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...config import OscSettings
from ...models import ActionResult, ServiceStatus, XAppSpec
from .containers import ContainerStatusReader
from .kube import core_api, describe_error
from .pods import pick_pod, service_status

PLANNED = "xApp build/deploy on O-RAN SC is not implemented yet (use the 'sim' profile)"


class OscXAppManager:
    """Pod status from the Kubernetes API, found by the `app` label, plus services that
    run as Docker containers on the host (`OscSettings.host_containers`).

    RIC platform services are labelled e.g. `app=ricplt-e2mgr`; xApp charts label
    their pods `app=<namespace>-<name>`, e.g. `app=ricxapp-mobiexpert-xapp`.
    """

    def __init__(
        self,
        settings: OscSettings,
        catalog: list[XAppSpec],
        xapp_root: Path | None = None,
        api: Any | None = None,
        docker_api: Any | None = None,
    ):
        self.settings = settings
        self._catalog = catalog
        self.xapp_root = xapp_root
        self._api = api  # created on first use, so a missing cluster fails calls, not startup
        self.containers = ContainerStatusReader(
            settings.host_containers, settings.docker_host, settings.request_timeout_s, docker_api
        )

    def catalog(self) -> list[XAppSpec]:
        return list(self._catalog)

    @property
    def api(self) -> Any:
        if self._api is None:
            self._api = core_api(self.settings)
        return self._api

    def xapp_label(self, spec: XAppSpec) -> str:
        return f"{self.settings.xapp_namespace}-{spec.pod_prefix}"

    def _pods_by_app(self, namespace: str, apps: list[str]) -> dict[str, list[Any]]:
        if not apps:
            return {}
        api = self.api  # config problems raise their own KubeError, not "could not reach"
        try:
            pods = api.list_namespaced_pod(
                namespace,
                label_selector=f"app in ({','.join(sorted(set(apps)))})",
                _request_timeout=self.settings.request_timeout_s,
            ).items
        except Exception as e:
            raise describe_error(e, f"listing pods in {namespace}") from e
        grouped: defaultdict[str, list[Any]] = defaultdict(list)
        for pod in pods:
            grouped[(pod.metadata.labels or {}).get("app", "")].append(pod)
        return grouped

    def services(self) -> list[ServiceStatus]:
        platform = self.settings.platform_services
        platform_pods = self._pods_by_app(self.settings.platform_namespace, list(platform.values()))
        xapp_pods = self._pods_by_app(
            self.settings.xapp_namespace, [self.xapp_label(s) for s in self._catalog]
        )
        now = datetime.now(timezone.utc)
        return [
            *(
                service_status(name, pick_pod(platform_pods.get(app, [])), now)
                for name, app in platform.items()
            ),
            *(
                service_status(s.display_name, pick_pod(xapp_pods.get(self.xapp_label(s), [])), now)
                for s in self._catalog
            ),
            *self.containers.statuses(now),
        ]

    def build(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)

    def deploy(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)

    def undeploy(self, name: str) -> ActionResult:
        raise NotImplementedError(PLANNED)
