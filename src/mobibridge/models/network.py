"""The network as the dashboard and agents see it: cells and their connected UEs."""

from __future__ import annotations

from pydantic import BaseModel, Field

from .mobiflow import BSFlow, UEFlow


class UE(BaseModel):
    """A UE and its MobiFlow history in one cell. Metadata is from its latest record."""

    ue_id: int
    nr_cell_id: int
    gnb_cu_ue_f1ap_id: int
    rnti: int
    s_tmsi: int
    mobile_id: str
    rrc_cipher_alg: int
    rrc_integrity_alg: int
    nas_cipher_alg: int
    nas_integrity_alg: int
    first_seen: int = Field(description="Timestamp of the UE's first record")
    last_seen: int = Field(description="Timestamp of the UE's latest record")
    flows: list[UEFlow] = Field(default_factory=list)


class Cell(BaseModel):
    """A base station (cell), from its latest BS MobiFlow record."""

    nr_cell_id: int
    mcc: str
    mnc: str
    tac: str
    report_period: int
    status: int = Field(description="1: connected, 2: disconnected")
    timestamp: int
    ues: dict[int, UE] = Field(default_factory=dict)

    @property
    def connected(self) -> bool:
        return self.status == 1


class Network(BaseModel):
    cells: dict[int, Cell] = Field(default_factory=dict)

    def active_ue_keys(self) -> set[tuple[int, int]]:
        """(cell, UE) pairs of UEs in connected cells. UE IDs repeat across cells."""
        return {
            (c.nr_cell_id, ue_id) for c in self.cells.values() if c.connected for ue_id in c.ues
        }


def build_network(bs_flows: list[BSFlow], ue_flows: list[UEFlow]) -> Network:
    """Group telemetry into cells and UEs.

    A cell is described by its latest BS record. A UE record older than its
    cell's latest BS record is from before the cell (re)connected, so it is
    dropped: the UE is not attached any more.
    """
    network = Network()
    for bs in sorted(bs_flows, key=lambda b: (b.timestamp, b.msg_id)):
        network.cells[bs.nr_cell_id] = Cell(
            nr_cell_id=bs.nr_cell_id,
            mcc=bs.mcc,
            mnc=bs.mnc,
            tac=bs.tac,
            report_period=bs.report_period,
            status=bs.status,
            timestamp=bs.timestamp,
        )

    for flow in sorted(ue_flows, key=lambda f: f.msg_id):
        cell = network.cells.get(flow.nr_cell_id)
        if cell is None or flow.timestamp < cell.timestamp:
            continue
        ue = cell.ues.get(flow.ue_id)
        meta = {
            "gnb_cu_ue_f1ap_id": flow.gnb_cu_ue_f1ap_id,
            "rnti": flow.rnti,
            "s_tmsi": flow.s_tmsi,
            "mobile_id": flow.mobile_id,
            "rrc_cipher_alg": flow.rrc_cipher_alg,
            "rrc_integrity_alg": flow.rrc_integrity_alg,
            "nas_cipher_alg": flow.nas_cipher_alg,
            "nas_integrity_alg": flow.nas_integrity_alg,
            "last_seen": flow.timestamp,
        }
        if ue is None:
            cell.ues[flow.ue_id] = UE(
                ue_id=flow.ue_id,
                nr_cell_id=flow.nr_cell_id,
                first_seen=flow.timestamp,
                flows=[flow],
                **meta,
            )
        else:
            for key, value in meta.items():
                setattr(ue, key, value)
            ue.flows.append(flow)
    return network
