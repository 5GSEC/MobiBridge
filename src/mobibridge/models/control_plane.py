"""E2SM-CP control-plane telemetry, as the MobiFlow xApp writes it to SDL.

Namespace `E2SM-CP` holds, per E2 node `<me>`:

    nodes               set   E2 nodes with an E2SM-CP subscription
    node:<me>           JSON  the node, its RAN function and supported attributes
    stream:<me>         JSON  newest (head) and oldest (low) event index kept, loss counters
    ev:<me>:<index>     JSON  one event; 10-digit index, contiguous per node
    ue:<me>:<ranUEID>   JSON  one UE connection
    ues:<me>            set   UE connections that have a context
    ue_ev:<me>:<ranUEID> set  event indexes of one UE

An event is one F1AP message and what it carries, as layers: F1AP, then the RRC
message in its container, then the NAS message in that. A base station is one
gNB-DU and gNB-CU pair, identified by the SCTP addresses of its F1 link.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

AttrValue = int | float | str | bool | None


class CpLayer(BaseModel):
    """One protocol layer of an event."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    proto: str = Field(description='"F1AP", "NR-RRC" or "NAS"')
    msg: str | None = Field(default=None, description="Message name; None when not decoded")
    code: int | None = Field(default=None, description="Procedure or message code")
    outcome: str | None = Field(
        default=None, description='F1AP only: "initiating", "successful" or "unsuccessful"'
    )
    channel: str | None = Field(
        default=None, alias="class", description='RRC channel, e.g. "UL-DCCH"'
    )
    epd: str | None = Field(default=None, description='NAS protocol discriminator, e.g. "5GMM"')
    opaque: str | None = Field(
        default=None, description='Why the message was not decoded, e.g. "ciphered"'
    )
    attrs: dict[str, AttrValue] = Field(default_factory=dict)


class CpEvent(BaseModel):
    """One control-plane message seen on the F1 link."""

    model_config = ConfigDict(extra="allow")

    idx: int = Field(description="Index in the node's stream; keeps increasing across runs")
    epoch: int = Field(description="Subscription run (ms); seq restarts with each run")
    seq: int
    t_us: int = Field(description="Time of the message, Unix epoch microseconds")
    dir: str = Field(description='"UL" (DU to CU) or "DL" (CU to DU)')
    ue: str | None = Field(default=None, description="RAN UE ID; None for node procedures")
    cell: str | None = Field(default=None, description='"<mcc>-<mnc>:<nr cell id>"')
    layers: list[CpLayer] = Field(default_factory=list)

    def attr(self, name: str) -> AttrValue:
        """An attribute from the first layer that has it."""
        for layer in self.layers:
            if name in layer.attrs:
                return layer.attrs[name]
        return None

    @property
    def du_ip(self) -> str | None:
        return _str(self.attr("ip.src" if self.dir == "UL" else "ip.dst"))

    @property
    def cu_ip(self) -> str | None:
        return _str(self.attr("ip.dst" if self.dir == "UL" else "ip.src"))

    @property
    def bs_id(self) -> str | None:
        """The base station (DU-CU pair) that carried the message, when the IPs are known."""
        if self.du_ip is None or self.cu_ip is None:
            return None
        return base_station_id(self.du_ip, self.cu_ip)

    @property
    def du_ue_id(self) -> int | None:
        value = self.attr("f1ap.gnb_du_ue_f1ap_id")
        return value if isinstance(value, int) else None


class CpStream(BaseModel):
    model_config = ConfigDict(extra="allow")

    me_id: str
    ran_function_id: int | None = None
    epoch: int | None = None
    head: int = Field(description="Index of the newest event; -1 when there is none")
    low: int = Field(description="Index of the oldest event kept; older ones are deleted")
    next_seq: int | None = None
    dropped: int = 0
    lost: int = 0
    schema_version: str | None = None
    updated_at_ms: int | None = None


class UeContext(BaseModel):
    """One UE connection, from its first to its last event."""

    model_config = ConfigDict(extra="allow")

    ran_ue_id: str
    epoch: int | None = None
    cell: str | None = None
    gnb_du_ue_f1ap_id: int | None = None
    gnb_cu_ue_f1ap_id: int | None = None
    c_rnti: int | None = None
    gnb_du_id: int | None = None
    first_idx: int | None = None
    last_idx: int | None = None
    first_t_us: int | None = None
    last_t_us: int | None = None
    n_events: int = 0
    released_t_us: int | None = Field(default=None, description="Set at F1AP UE Context Release")
    updated_at_ms: int | None = None


class CpAttribute(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int | None = None
    name: str
    type: str | None = None
    description: str | None = None
    stability: str | None = None


class CpNode(BaseModel):
    """An E2 node with an E2SM-CP subscription."""

    me_id: str
    plmn_id: str | None = None
    nb_id: str | None = None
    ran_function_id: int | None = None
    status: str | None = Field(default=None, description='Subscription status, e.g. "active"')
    subscribed_at_ms: int | None = None
    schema_version: str | None = None
    attributes: list[CpAttribute] = Field(default_factory=list)

    @classmethod
    def from_sdl(cls, me_id: str, raw: dict[str, Any] | None) -> CpNode:
        """Flatten `node:<me>`, keeping its E2SM-CP RAN function."""
        raw = raw or {}
        functions = raw.get("ran_functions") or []
        fn = next(
            (f for f in functions if (f.get("ran_function") or {}).get("short_name") == "E2SM-CP"),
            functions[0] if functions else {},
        )
        return cls(
            me_id=raw.get("me_id") or me_id,
            plmn_id=raw.get("plmn_id"),
            nb_id=raw.get("nb_id"),
            ran_function_id=fn.get("ran_function_id"),
            status=fn.get("status"),
            subscribed_at_ms=fn.get("subscribed_at_ms"),
            schema_version=(fn.get("ran_function") or {}).get("schema_version"),
            attributes=[CpAttribute.model_validate(a) for a in fn.get("attributes") or []],
        )


class BaseStation(BaseModel):
    """A gNB-DU and gNB-CU pair, from the F1 messages between them."""

    id: str = Field(description='"<du ip>-<cu ip>"')
    du_ip: str
    cu_ip: str
    gnb_du_id: int | None = Field(default=None, description="From F1 Setup Request")
    du_name: str | None = Field(default=None, description="From F1 Setup Request")
    cu_name: str | None = Field(default=None, description="From F1 Setup Response")
    first_t_us: int
    last_t_us: int
    n_events: int = 0


class CpNodeOverview(BaseModel):
    node: CpNode
    stream: CpStream | None = None
    ues: list[UeContext] = Field(default_factory=list)


class CpEventPage(BaseModel):
    """Events of one node, oldest first, and what is known about the stream."""

    node: str
    head: int
    low: int
    dropped: int = 0
    lost: int = 0
    events: list[CpEvent] = Field(default_factory=list)
    base_stations: list[BaseStation] = Field(default_factory=list)
    more: bool = Field(default=False, description="Newer events exist; ask again with `after`")
    missed: int = Field(
        default=0, description="Events after `after` that were deleted before they were read"
    )
    reset: bool = Field(
        default=False, description="`after` was past the newest event: the stream restarted"
    )


def base_station_id(du_ip: str, cu_ip: str) -> str:
    return f"{du_ip}-{cu_ip}"


def base_stations(events: list[CpEvent]) -> list[BaseStation]:
    """The DU-CU pairs seen in these events, with names and DU ID from F1 Setup."""
    found: dict[str, BaseStation] = {}
    for e in events:
        du_ip, cu_ip = e.du_ip, e.cu_ip
        if du_ip is None or cu_ip is None:
            continue
        key = base_station_id(du_ip, cu_ip)
        bs = found.get(key)
        if bs is None:
            bs = found[key] = BaseStation(
                id=key, du_ip=du_ip, cu_ip=cu_ip, first_t_us=e.t_us, last_t_us=e.t_us
            )
        bs.first_t_us = min(bs.first_t_us, e.t_us)
        bs.last_t_us = max(bs.last_t_us, e.t_us)
        bs.n_events += 1
        if isinstance(du_id := e.attr("f1ap.gnb_du_id"), int):
            bs.gnb_du_id = du_id
        if du_name := _str(e.attr("f1ap.gnb_du_name")):
            bs.du_name = du_name
        if cu_name := _str(e.attr("f1ap.gnb_cu_name")):
            bs.cu_name = cu_name
    return list(found.values())


def _str(value: AttrValue) -> str | None:
    return value if isinstance(value, str) and value else None
