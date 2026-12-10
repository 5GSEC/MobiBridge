"""MobiFlow telemetry records, as written to SDL by the MobiFlow Auditor xApp.

Records are `;`-separated strings. Field order and meaning follow the MobiFlow
v2 definition; each field's description is also what the LLM sees when it asks
how to read the data (see `describe_model`).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

ALG_VALUES = "0: None, 1: AES, 2: SNOW3G, 3: ZUC"

# Field order in the raw record.
UE_FIELDS = (
    "msg_type", "msg_id", "mobiflow_ver", "generator_name", "timestamp", "nr_cell_id",
    "gnb_cu_ue_f1ap_id", "gnb_du_ue_f1ap_id", "rnti", "s_tmsi", "mobile_id",
    "rrc_cipher_alg", "rrc_integrity_alg", "nas_cipher_alg", "nas_integrity_alg",
    "rrc_msg", "nas_msg", "rrc_state", "nas_state", "rrc_sec_state",
    "reserved_field_1", "reserved_field_2", "reserved_field_3",
)  # fmt: skip
BS_FIELDS = (
    "msg_type", "msg_id", "timestamp", "mobiflow_ver", "generator_name", "nr_cell_id",
    "mcc", "mnc", "tac", "report_period", "status",
)  # fmt: skip


class RecordError(ValueError):
    """A telemetry record could not be parsed."""


def _split(record: str, fields: tuple[str, ...], kind: str) -> dict[str, str]:
    parts = [p.strip() for p in record.strip().split(";")]
    if len(parts) != len(fields) or parts[0] != kind:
        raise RecordError(f"not a {kind} MobiFlow record ({len(parts)} fields): {record[:80]!r}")
    return dict(zip(fields, parts, strict=True))


class UEFlow(BaseModel):
    """One UE MobiFlow record: a single RRC/NAS message and the UE's state after it."""

    model_config = ConfigDict(frozen=True)

    msg_id: int = Field(description="Unique, increasing index of this record")
    mobiflow_ver: str = Field(description='MobiFlow format version, e.g. "v2.1"')
    generator_name: str = Field(description='Name of the generator, e.g. "SECSM"')
    timestamp: int = Field(description="Time of the message, Unix epoch seconds")
    nr_cell_id: int = Field(description="NR cell (base station) the UE is attached to")
    gnb_cu_ue_f1ap_id: int = Field(description="UE identifier assigned by the gNB-CU")
    gnb_du_ue_f1ap_id: int = Field(description="UE identifier assigned by the gNB-DU (UE ID)")
    rnti: int = Field(description="Radio Network Temporary Identifier")
    s_tmsi: int = Field(description="S-Temporary Mobile Subscriber Identity")
    mobile_id: str = Field(description="Mobile identity (e.g. SUPI/IMSI); may be empty")
    rrc_cipher_alg: int = Field(description=f"RRC ciphering algorithm. {ALG_VALUES}")
    rrc_integrity_alg: int = Field(description=f"RRC integrity algorithm. {ALG_VALUES}")
    nas_cipher_alg: int = Field(description=f"NAS ciphering algorithm. {ALG_VALUES}")
    nas_integrity_alg: int = Field(description=f"NAS integrity algorithm. {ALG_VALUES}")
    rrc_msg: str = Field(description="RRC message name")
    nas_msg: str = Field(description="NAS message name; empty may mean the message is encrypted")
    rrc_state: int = Field(
        description="0: INACTIVE, 1: RRC_IDLE, 2: RRC_CONNECTED, 3: RRC_RECONFIGURED"
    )
    nas_state: int = Field(
        description="0: EMM_DEREGISTERED, 1: EMM_REGISTER_INIT, 2: EMM_REGISTERED"
    )
    rrc_sec_state: int = Field(description="0: security context does not exist, 1: exists")
    reserved_field_1: int = Field(default=0, description="Reserved")
    reserved_field_2: int = Field(default=0, description="Reserved")
    reserved_field_3: int = Field(default=0, description="Reserved")

    @property
    def ue_id(self) -> int:
        return self.gnb_du_ue_f1ap_id

    @classmethod
    def parse(cls, record: str) -> UEFlow:
        values = _split(record, UE_FIELDS, "UE")
        del values["msg_type"]
        return cls.model_validate(values)


class BSFlow(BaseModel):
    """One base-station MobiFlow record: the cell's identity and connection status."""

    model_config = ConfigDict(frozen=True)

    msg_id: int = Field(description="Unique, increasing index of this record")
    timestamp: int = Field(description="Time of the report, Unix epoch seconds")
    mobiflow_ver: str = Field(description='MobiFlow format version, e.g. "v2.1"')
    generator_name: str = Field(description='Name of the generator, e.g. "SECSM"')
    nr_cell_id: int = Field(description="NR cell identifier")
    mcc: str = Field(description='Mobile Country Code, e.g. "208"')
    mnc: str = Field(description='Mobile Network Code, e.g. "099"')
    tac: str = Field(description="Tracking Area Code")
    report_period: int = Field(description="Reporting period in milliseconds")
    status: int = Field(description="1: connected, 2: disconnected")

    @property
    def connected(self) -> bool:
        return self.status == 1

    @classmethod
    def parse(cls, record: str) -> BSFlow:
        values = _split(record, BS_FIELDS, "BS")
        del values["msg_type"]
        return cls.model_validate(values)


def describe_model(model: type[BaseModel]) -> str:
    """Field-by-field description of a model, for humans and LLMs."""
    lines = [f"{model.__name__}: {(model.__doc__ or '').strip()}"]
    for name, field in model.model_fields.items():
        annotation = getattr(field.annotation, "__name__", str(field.annotation))
        lines.append(f"- {name} ({annotation}): {field.description or ''}")
    return "\n".join(lines)
