"""E2SM-KPM measurements, as the KPM xApp writes them to SDL.

Namespace `E2SM-KPM` holds, per E2 node `<me>`:

    nodes                 set   E2 nodes with a KPM subscription
    node:<me>             JSON  the node, its RAN function, measurements and periods
    recs:<me>             set   start time (Unix ms) of every record kept
    rec:<me>:<start_ms>   JSON  one granularity period: {start_ms, granularity_ms, values}
    latest:<me>           JSON  a copy of the newest record

A record holds one value per measurement for one granularity period (for example
2 s). The node sends a report every reporting period (for example 10 s), so
records arrive in batches of reporting / granularity.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

KpmValue = int | float | None


class KpmNode(BaseModel):
    """An E2 node with an E2SM-KPM subscription."""

    me_id: str
    plmn_id: str | None = None
    nb_id: str | None = None
    ran_function_id: int | None = None
    oid: str | None = None
    status: str | None = Field(default=None, description='Subscription status, e.g. "active"')
    subscription_id: str | None = None
    subscribed_at_ms: int | None = None
    granularity_ms: int | None = Field(default=None, description="Length of one record")
    reporting_period_ms: int | None = Field(default=None, description="Time between reports")
    measurements: list[str] = Field(default_factory=list)
    updated_at_ms: int | None = None

    @classmethod
    def from_sdl(cls, me_id: str, raw: dict[str, Any] | None) -> KpmNode:
        """Flatten `node:<me>`, keeping its first RAN function with measurements."""
        raw = raw or {}
        functions = raw.get("ran_functions") or []
        fallback = functions[0] if functions else {}
        fn = next((f for f in functions if f.get("measurements")), fallback)
        return cls(
            me_id=raw.get("me_id") or me_id,
            plmn_id=raw.get("plmn_id"),
            nb_id=raw.get("nb_id"),
            ran_function_id=fn.get("ran_function_id"),
            oid=fn.get("oid"),
            status=fn.get("status"),
            subscription_id=fn.get("subscription_id"),
            subscribed_at_ms=fn.get("subscribed_at_ms"),
            granularity_ms=fn.get("granularity_period_ms"),
            reporting_period_ms=fn.get("reporting_period_ms"),
            measurements=list(fn.get("measurements") or []),
            updated_at_ms=raw.get("updated_at_ms"),
        )


class KpmRecord(BaseModel):
    """The measurements of one granularity period."""

    model_config = ConfigDict(extra="allow")

    start_ms: int = Field(description="Start of the period, Unix epoch ms")
    granularity_ms: int | None = None
    values: dict[str, KpmValue] = Field(default_factory=dict)


class KpmNodeOverview(BaseModel):
    node: KpmNode
    latest: KpmRecord | None = None


class KpmSeries(BaseModel):
    """One node's records in a time window that ends at its newest record."""

    node: str
    granularity_ms: int
    reporting_period_ms: int | None = None
    measurements: list[str] = Field(default_factory=list)
    window_ms: int
    newest_ms: int | None = Field(default=None, description="Start of the newest record")
    records: list[KpmRecord] = Field(default_factory=list, description="Oldest first")
    reset: bool = Field(
        default=False, description="`after_ms` was past the newest record: records were cleared"
    )
