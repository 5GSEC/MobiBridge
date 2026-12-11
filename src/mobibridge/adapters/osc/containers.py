"""Services that run as Docker containers on a host rather than as pods in the RIC
cluster, e.g. the MobiFlow Agent next to the gNB. Status comes from the Docker
Engine API (`docker` package), not from parsing `docker ps`.

Checked independently of Kubernetes: if Docker cannot be reached, these services
are reported as "Unreachable" and the cluster's services are still shown.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from ...models import ServiceStatus, XAppState
from .pods import human_age

log = logging.getLogger(__name__)

NEVER = "0001-01-01T00:00:00Z"  # Docker's "no time", e.g. FinishedAt of a running container

STATES: dict[str, tuple[str, XAppState]] = {
    "created": ("Created", XAppState.PENDING),
    "restarting": ("Restarting", XAppState.FAILED),  # crash loop under a restart policy
    "removing": ("Removing", XAppState.PENDING),
    "paused": ("Paused", XAppState.UNKNOWN),
    "dead": ("Dead", XAppState.FAILED),
}


def parse_time(value: str | None) -> datetime | None:
    """Docker timestamps: RFC 3339 with nanoseconds, e.g. 2026-11-09T20:42:56.998690786Z."""
    if not value or value.startswith("0001-01-01"):
        return None
    m = re.fullmatch(r"(.+?T\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", value)
    if m is None:
        return None
    base, fraction, zone = m.groups()
    micro = (fraction or "0")[:6].ljust(6, "0")
    return datetime.fromisoformat(f"{base}.{micro}{'+00:00' if zone == 'Z' else zone}")


def name_pattern(container: str) -> str:
    """Docker `name` filter matching the container or a numbered instance of it:
    "mobiflow-agent" matches mobiflow-agent and mobiflow-agent-0, but not
    mobiflow-agent-builder. Docker matches it as a regular expression against
    names with a leading "/"."""
    return f"^/{re.escape(container)}(-[0-9]+)?$"


def container_status(name: str, info: dict[str, Any], now: datetime) -> ServiceStatus:
    """`docker inspect` output -> ServiceStatus. Age is time since start while running,
    and time since it stopped otherwise (as `docker ps` shows "Exited (0) 5 minutes ago")."""
    state = info.get("State") or {}
    status = state.get("Status", "")
    started = parse_time(state.get("StartedAt"))
    finished = parse_time(state.get("FinishedAt"))

    if status == "running":
        health = (state.get("Health") or {}).get("Status")
        reason, xstate = {
            "unhealthy": ("Unhealthy", XAppState.FAILED),
            "starting": ("Starting", XAppState.PENDING),
        }.get(health, ("Running", XAppState.RUNNING))
        since = started
    elif status == "exited":
        reason, xstate = f"Exited ({state.get('ExitCode', '?')})", XAppState.FAILED
        since = finished
    else:
        reason, xstate = STATES.get(status, (status.capitalize() or "Unknown", XAppState.UNKNOWN))
        since = finished or started

    return ServiceStatus(
        name=name,
        state=xstate,
        reason=reason,
        pod=(info.get("Name") or "").lstrip("/") or None,
        ready="1/1" if xstate is XAppState.RUNNING else "0/1",
        restarts=info.get("RestartCount"),
        age=human_age((now - since).total_seconds()) if since else None,
    )


class ContainerStatusReader:
    """Status of named Docker containers: {display name: container name}. A name also
    matches its numbered instances (name-0, name-1, ...); see `name_pattern`."""

    def __init__(
        self,
        containers: dict[str, str],
        docker_host: str | None = None,
        timeout_s: float = 10,
        api: Any | None = None,
    ):
        self.containers = containers
        self.docker_host = docker_host
        self.timeout_s = timeout_s
        self._api = api
        self._last_error: str | None = None

    def _connect(self) -> Any:
        try:
            import docker
        except ImportError as e:
            raise RuntimeError(
                "container status needs the docker package: pip install 'mobibridge[osc]'"
            ) from e
        if self.docker_host:
            return docker.APIClient(base_url=self.docker_host, timeout=self.timeout_s)
        return docker.from_env(timeout=self.timeout_s).api  # DOCKER_HOST or the local socket

    def statuses(self, now: datetime | None = None) -> list[ServiceStatus]:
        if not self.containers:
            return []
        now = now or datetime.now(timezone.utc)
        try:
            if self._api is None:
                self._api = self._connect()
            result = [
                self._one(name, container, now) for name, container in self.containers.items()
            ]
        except Exception as e:
            self._api = None  # reconnect next time, e.g. after the Docker daemon restarts
            self._warn(e)
            return [
                ServiceStatus(name=name, state=XAppState.UNKNOWN, reason="Unreachable")
                for name in self.containers
            ]
        self._last_error = None
        return result

    def _one(self, name: str, container: str, now: datetime) -> ServiceStatus:
        matches = self._api.containers(all=True, filters={"name": name_pattern(container)})
        if not matches:
            return ServiceStatus(name=name, state=XAppState.NOT_DEPLOYED)
        # Several instances (agent-0, agent-1, or a stopped old one): prefer a running
        # container, then the newest.
        chosen = max(matches, key=lambda c: (c.get("State") == "running", c.get("Created", 0)))
        try:
            info = self._api.inspect_container(chosen["Id"])
        except Exception as e:
            if getattr(getattr(e, "response", None), "status_code", None) == 404:
                return ServiceStatus(name=name, state=XAppState.NOT_DEPLOYED)  # just removed
            raise
        return container_status(name, info, now)

    def _warn(self, e: Exception) -> None:
        message = f"{type(e).__name__}: {e}"
        if message == self._last_error:
            return  # the dashboard polls every few seconds; say it once per new error
        self._last_error = message
        hint = " (is this user in the docker group?)" if "ermission denied" in message else ""
        log.warning("cannot read container status from Docker%s: %s", hint, message)
