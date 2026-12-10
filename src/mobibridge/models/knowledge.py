"""Threat knowledge (MITRE FiGHT techniques)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Technique(BaseModel):
    id: str = Field(description='Technique ID, e.g. "FGT5018.001"')
    name: str
    description: str
    tactics: list[str] = Field(default_factory=list)
    platform: str | None = None
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Remaining FiGHT fields (detection, mitigations, procedure examples, ...)",
    )


class ScoredTechnique(BaseModel):
    technique: Technique
    score: float = Field(description="Relevance, higher is better")
