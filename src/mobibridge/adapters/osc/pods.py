"""Kubernetes pod objects -> `ServiceStatus`. Pure functions, no API calls.

Works on the `kubernetes` client's V1Pod objects (or anything with the same
attributes), so it is tested without a cluster.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from ...models import ServiceStatus, XAppState

PENDING_REASONS = {"Pending", "ContainerCreating", "PodInitializing", "Terminating"}


def pod_reason(pod: Any) -> str:
    """The STATUS column of `kubectl get pods`: "Running", "CrashLoopBackOff", ..."""
    if pod.metadata.deletion_timestamp is not None:
        return "Terminating"
    status = pod.status

    init_statuses = status.init_container_statuses or []
    for i, c in enumerate(init_statuses):
        if c.state.terminated is not None and c.state.terminated.exit_code == 0:
            continue
        if c.state.terminated is not None:
            return f"Init:{c.state.terminated.reason or 'Error'}"
        if c.state.waiting is not None and c.state.waiting.reason not in (None, "PodInitializing"):
            return f"Init:{c.state.waiting.reason}"
        return f"Init:{i}/{len(init_statuses)}"

    # A container that is not running explains the pod's state better than the phase.
    for c in status.container_statuses or []:
        if c.state.waiting is not None and c.state.waiting.reason:
            return c.state.waiting.reason
        if c.state.terminated is not None:
            return c.state.terminated.reason or "Error"
    return status.reason or status.phase or "Unknown"


def reason_state(reason: str) -> XAppState:
    if reason == "Running":
        return XAppState.RUNNING
    if reason in PENDING_REASONS or (reason.startswith("Init:") and "/" in reason):
        return XAppState.PENDING
    if reason == "Unknown":
        return XAppState.UNKNOWN
    # CrashLoopBackOff, Error, ImagePullBackOff, OOMKilled, Evicted, Completed, ...
    # (an xApp is a long-running service, so even a clean exit is a failure)
    return XAppState.FAILED


def human_age(seconds: float) -> str:
    """Approximately kubectl's AGE format: 45s, 3m20s, 95m, 5h30m, 20h, 4d20h, 31d, 2y."""
    s = max(int(seconds), 0)
    m, h, d = s // 60, s // 3600, s // 86400
    if s < 120:
        return f"{s}s"
    if m < 10:
        return f"{m}m{s % 60}s" if s % 60 else f"{m}m"
    if h < 3:
        return f"{m}m"
    if h < 8:
        return f"{h}h{m % 60}m" if m % 60 else f"{h}h"
    if h < 48:
        return f"{h}h"
    if d < 8:
        return f"{d}d{h % 24}h" if h % 24 else f"{d}d"
    if d < 365 * 2:
        return f"{d}d"
    return f"{d // 365}y"


def pick_pod(pods: Sequence[Any]) -> Any | None:
    """The pod that represents a service: the newest one not being deleted.

    During a rollout or restart a service briefly has two pods; the old one is
    terminating and the new one is starting.
    """
    if not pods:
        return None
    live = [p for p in pods if p.metadata.deletion_timestamp is None] or list(pods)
    return max(live, key=lambda p: p.metadata.creation_timestamp)


def service_status(name: str, pod: Any | None, now: datetime) -> ServiceStatus:
    if pod is None:
        return ServiceStatus(name=name, state=XAppState.NOT_DEPLOYED)
    reason = pod_reason(pod)
    containers = pod.status.container_statuses or []
    total = len(pod.spec.containers) if pod.spec and pod.spec.containers else len(containers)
    started = pod.status.start_time or pod.metadata.creation_timestamp
    return ServiceStatus(
        name=name,
        state=reason_state(reason),
        reason=reason,
        pod=pod.metadata.name,
        ready=f"{sum(1 for c in containers if c.ready)}/{total}",
        restarts=sum(c.restart_count or 0 for c in containers),
        age=human_age((now - started).total_seconds()) if started else None,
    )
