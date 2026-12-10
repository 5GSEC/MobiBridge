"""RAN (CU/DU) configuration and health."""

from __future__ import annotations

import hashlib

from pydantic import BaseModel, Field


def config_version(text: str) -> str:
    """Short content hash; used to detect that the config changed underneath you."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class RanConfig(BaseModel):
    target: str = Field(description='Which RAN function, e.g. "gnb-cu"')
    format: str = Field(description='Config syntax, e.g. "oai-libconfig" or "yaml"')
    text: str
    version: str = Field(description="Content hash; pass it back when applying a change")


class ConfigCheck(BaseModel):
    """Result of validating a proposed config against the current one."""

    valid: bool
    problems: list[str] = Field(default_factory=list)
    diff: str = Field(description="Unified diff from the current config")
    current_version: str


class RanHealth(BaseModel):
    target: str
    running: bool | None = Field(description="None when the adapter cannot tell")
    detail: str = ""
