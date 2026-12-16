"""The base stations and UEs the RIC knows, as a dashboard shows them.

One F1 agent watches one F1 interface, so an E2 node, its CU-DU pair and its cell
are one base station here. It is active while the xApp keeps its node record with
an active subscription; after that only its stream and UE contexts remain.

`from_network` gives the same view of legacy MobiFlow data (the simulator).
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, Field

from .control_plane import CpEvent, CpNode, CpStream, UeContext
from .network import Network

# 5GS mobile identity types (TS 24.501, 9.11.3.4)
MOBILE_IDENTITY_TYPES = {
    1: "SUCI",
    2: "5G-GUTI",
    3: "IMEI",
    4: "5G-S-TMSI",
    5: "IMEISV",
    6: "MAC address",
    7: "EUI-64",
}
SUBSCRIPTION_ACTIVE = "active"


class UeState(str, Enum):
    CONNECTED = "connected"
    RELEASED = "released"
    IDLE = "idle"  # placeholder: E2SM-CP telemetry does not tell idle UEs apart yet
    UNKNOWN = "unknown"  # not released, but its base station is not monitored any more


class UeIdentity(BaseModel):
    """The permanent or temporary identity a UE registered with."""

    type: str = Field(description='e.g. "SUCI"')
    value: str | None = Field(default=None, description="None when only the type was reported")


class RanUe(BaseModel):
    """One UE connection."""

    id: str = Field(description="Unique in its base station (E2SM-CP: the RAN UE ID)")
    du_ue_id: int | None = Field(default=None, description="gNB-DU UE F1AP ID; may be reused")
    cu_ue_id: int | None = None
    c_rnti: int | None = None
    state: UeState
    identity: UeIdentity | None = None
    last_update_ms: int | None = None


class RanBaseStation(BaseModel):
    id: str = Field(description="E2 node ID")
    active: bool
    subscription_status: str | None = Field(
        default=None, description="None when the node record was removed"
    )
    mcc: str | None = None
    mnc: str | None = None
    cell_ids: list[int] = Field(default_factory=list)
    subscribed_at_ms: int | None = None
    last_event_ms: int | None = None
    ues: list[RanUe] = Field(default_factory=list)

    def connected_du_ue_ids(self) -> set[int]:
        return {
            u.du_ue_id for u in self.ues if u.state is UeState.CONNECTED and u.du_ue_id is not None
        }


def identity_from_events(events: list[CpEvent]) -> UeIdentity | None:
    """The identity in a UE's registration request; one with a value is preferred."""
    found = None
    for e in events:
        suci = e.attr("nas.suci_imsi")
        if isinstance(suci, str) and suci:
            return UeIdentity(type="SUCI", value=suci)
        kind = e.attr("nas.mobile_identity_type")
        if found is None and kind in MOBILE_IDENTITY_TYPES:
            found = UeIdentity(type=MOBILE_IDENTITY_TYPES[kind])
    return found


def base_station_view(
    node: CpNode,
    stream: CpStream | None,
    ues: list[UeContext],
    identities: dict[str, UeIdentity | None],
) -> RanBaseStation:
    active = node.status == SUBSCRIPTION_ACTIVE
    mcc, mnc, cells = _cell_info(node, ues)
    return RanBaseStation(
        id=node.me_id,
        active=active,
        subscription_status=node.status,
        mcc=mcc,
        mnc=mnc,
        cell_ids=cells,
        subscribed_at_ms=node.subscribed_at_ms,
        last_event_ms=stream.updated_at_ms if stream else None,
        ues=[
            RanUe(
                id=u.ran_ue_id,
                du_ue_id=u.gnb_du_ue_f1ap_id,
                cu_ue_id=u.gnb_cu_ue_f1ap_id,
                c_rnti=u.c_rnti,
                state=_ue_state(u, active),
                identity=identities.get(u.ran_ue_id),
                last_update_ms=u.last_t_us // 1000 if u.last_t_us is not None else None,
            )
            for u in ues
        ],
    )


def from_network(network: Network) -> list[RanBaseStation]:
    """The same view of legacy MobiFlow cells and UEs."""
    out = []
    for cell in network.cells.values():
        state = UeState.CONNECTED if cell.connected else UeState.UNKNOWN
        last = max([cell.timestamp, *(u.last_seen for u in cell.ues.values())])
        out.append(
            RanBaseStation(
                id=str(cell.nr_cell_id),
                active=cell.connected,
                subscription_status=SUBSCRIPTION_ACTIVE if cell.connected else None,
                mcc=cell.mcc,
                mnc=cell.mnc,
                cell_ids=[cell.nr_cell_id],
                subscribed_at_ms=_ms(cell.timestamp),
                last_event_ms=_ms(last),
                ues=[
                    RanUe(
                        id=str(u.ue_id),
                        du_ue_id=u.ue_id,
                        cu_ue_id=u.gnb_cu_ue_f1ap_id,
                        c_rnti=u.rnti,
                        state=state,
                        identity=_legacy_identity(u.mobile_id),
                        last_update_ms=_ms(u.last_seen),
                    )
                    for u in cell.ues.values()
                ],
            )
        )
    return out


def _ue_state(ue: UeContext, bs_active: bool) -> UeState:
    if ue.released_t_us is not None:
        return UeState.RELEASED
    return UeState.CONNECTED if bs_active else UeState.UNKNOWN


def _cell_info(node: CpNode, ues: list[UeContext]) -> tuple[str | None, str | None, list[int]]:
    """MCC, MNC and cell IDs from the UEs' cells ("208-99:12345678").

    UE contexts expire, so without one they come from the node: its name
    ("gnb_208_099_...", digits padded to three) and its gNB ID, which is the cell
    ID of a single-cell OAI gNB.
    """
    mcc = mnc = None
    cells: list[int] = []
    for u in ues:
        if m := re.fullmatch(r"(\d+)-(\d+):(\d+)", u.cell or ""):
            mcc, mnc = m[1], m[2]
            if int(m[3]) not in cells:
                cells.append(int(m[3]))
    if mcc is None and (m := re.match(r"gnb_(\d{3})_(\d{3})_", node.me_id)):
        mcc, mnc = m[1], m[2][1:] if m[2].startswith("0") else m[2]
    if not cells:
        if node.nb_id and re.fullmatch(r"[01]+", node.nb_id):
            cells.append(int(node.nb_id, 2))
        elif m := re.fullmatch(r"gnb_\d{3}_\d{3}_([0-9a-f]+)", node.me_id):
            cells.append(int(m[1], 16))  # the node record is gone
    return mcc, mnc, cells


def _legacy_identity(mobile_id: str) -> UeIdentity | None:
    value = mobile_id.strip()
    if not value or value == "0":
        return None
    return UeIdentity(type="SUCI" if value.lower().startswith("suci") else "IMSI", value=value)


def _ms(timestamp: int) -> int:
    """Legacy records have seconds or milliseconds."""
    return timestamp * 1000 if timestamp < 10**12 else timestamp
