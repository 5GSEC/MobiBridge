"""xApps on the near-RT RIC and results of lifecycle actions."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class XAppSpec(BaseModel):
    """An xApp MobiBridge knows how to build and deploy."""

    name: str = Field(description='Short name, e.g. "MobieXpert"')
    display_name: str = Field(description='Name shown in the UI, e.g. "MobieXpert xApp"')
    repo_url: str
    branch: str = "main"
    pod_prefix: str = Field(description="Prefix of the xApp's pod name in the RIC cluster")


class XAppState(str, Enum):
    NOT_DEPLOYED = "not_deployed"
    PENDING = "pending"
    RUNNING = "running"
    FAILED = "failed"
    UNKNOWN = "unknown"


class ServiceStatus(BaseModel):
    """A RIC service or xApp and the state of its pod."""

    name: str = Field(description="Display name")
    state: XAppState
    reason: str | None = Field(
        default=None, description='Status as `kubectl get pods` shows it, e.g. "CrashLoopBackOff"'
    )
    pod: str | None = None
    ready: str | None = Field(default=None, description='Ready containers, e.g. "1/1"')
    restarts: int | None = None
    age: str | None = None


class ActionResult(BaseModel):
    """Outcome of a build / deploy / restart action."""

    ok: bool
    message: str
    logs: list[str] = Field(default_factory=list)


DEFAULT_XAPPS = [
    XAppSpec(
        name="MobieXpert",
        display_name="MobieXpert xApp",
        repo_url="https://github.com/5GSEC/MobieXpert.git",
        pod_prefix="mobiexpert-xapp",
    ),
    XAppSpec(
        name="MobiWatch",
        display_name="MobiWatch xApp",
        repo_url="https://github.com/5GSEC/MobiWatch.git",
        pod_prefix="mobiwatch-xapp",
    ),
    XAppSpec(
        name="mobiflow-auditor",
        display_name="MobiFlow Auditor xApp",
        repo_url="https://github.com/5GSEC/MobiFlow-Auditor.git",
        pod_prefix="mobiflow-auditor",
    ),
]
