"""Built-in operations. Results are bounded so they fit in an LLM's context."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from ..models import (
    ActionResult,
    BSFlow,
    ConfigCheck,
    Event,
    Network,
    RanConfig,
    RanHealth,
    ScoredTechnique,
    ServiceStatus,
    Technique,
    UEFlow,
    XAppSpec,
    describe_model,
)
from ..safety import Risk
from .catalog import operation

if TYPE_CHECKING:
    from ..bridge import Bridge

UeId = Annotated[int | None, Field(description="Only this UE (gNB-DU UE F1AP ID)")]
CellId = Annotated[int | None, Field(description="Only this NR cell ID")]
XAppName = Annotated[str, Field(description='xApp name, e.g. "MobieXpert" or "MobieXpert xApp"')]


# ------------------------------------------------------------------ telemetry


@operation()
def get_network(
    bridge: Bridge,
    include_flows: Annotated[
        bool, Field(description="Include each UE's MobiFlow history (large)")
    ] = False,
) -> Network:
    """Cells (base stations) and the UEs currently attached to each."""
    network = bridge.network()
    if not include_flows:
        for cell in network.cells.values():
            for ue in cell.ues.values():
                ue.flows = []
    return network


@operation()
def list_ue_flows(
    bridge: Bridge,
    ue_id: UeId = None,
    cell_id: CellId = None,
    indexes: Annotated[
        list[int] | None, Field(description="Only these msg_ids (e.g. from an event)")
    ] = None,
    limit: Annotated[int, Field(ge=1, le=1000, description="Most recent N records")] = 100,
) -> list[UEFlow]:
    """UE MobiFlow telemetry records (RRC/NAS messages and UE state), oldest first."""
    flows = bridge.telemetry.ue_flows(indexes)
    flows = [
        f
        for f in flows
        if (ue_id is None or f.ue_id == ue_id) and (cell_id is None or f.nr_cell_id == cell_id)
    ]
    return sorted(flows, key=lambda f: f.msg_id)[-limit:]


@operation()
def list_bs_flows(bridge: Bridge, cell_id: CellId = None) -> list[BSFlow]:
    """Base-station MobiFlow records (cell identity and connection status)."""
    return [b for b in bridge.telemetry.bs_flows() if cell_id is None or b.nr_cell_id == cell_id]


@operation()
def list_events(
    bridge: Bridge,
    ue_id: UeId = None,
    cell_id: CellId = None,
    source: Annotated[
        str | None, Field(description='Only events whose source starts with this, e.g. "MobiWatch"')
    ] = None,
    active_only: Annotated[
        bool, Field(description="Only events for UEs still attached to a live cell")
    ] = False,
    limit: Annotated[int, Field(ge=1, le=500, description="Most recent N events")] = 50,
) -> list[Event]:
    """Security events detected by MobieXpert and MobiWatch, newest first."""
    events = [
        e
        for e in bridge.events()
        if (ue_id is None or e.ue_id == ue_id)
        and (cell_id is None or e.cell_id == cell_id)
        and (source is None or e.source.startswith(source))
        and (e.active or not active_only)
    ]
    return sorted(events, key=lambda e: e.timestamp, reverse=True)[:limit]


@operation()
def describe_telemetry(bridge: Bridge, kind: Literal["ue_flow", "bs_flow", "event"]) -> str:
    """Explain every field of a telemetry record type and how to read its values."""
    return describe_model({"ue_flow": UEFlow, "bs_flow": BSFlow, "event": Event}[kind])


# ---------------------------------------------------------------------- xApps


@operation()
def list_services(bridge: Bridge) -> list[ServiceStatus]:
    """RIC platform services and xApps, with the state of their pods."""
    return bridge.xapps.services()


@operation()
def list_xapps(bridge: Bridge) -> list[XAppSpec]:
    """xApps that can be built and deployed."""
    return bridge.xapps.catalog()


@operation(risk=Risk.WRITE, resource="xapps")
def build_xapp(bridge: Bridge, name: XAppName) -> ActionResult:
    """Build an xApp's container image. Does not affect the running network."""
    return bridge.xapps.build(name)


@operation(risk=Risk.DISRUPTIVE, resource="xapps")
def deploy_xapp(bridge: Bridge, name: XAppName) -> ActionResult:
    """Deploy (or redeploy) an xApp on the near-RT RIC."""
    return bridge.xapps.deploy(name)


@operation(risk=Risk.DISRUPTIVE, resource="xapps")
def undeploy_xapp(bridge: Bridge, name: XAppName) -> ActionResult:
    """Remove an xApp from the near-RT RIC. Its detections stop."""
    return bridge.xapps.undeploy(name)


# ------------------------------------------------------------------------ RAN


@operation()
def get_ran_config(bridge: Bridge) -> RanConfig:
    """The RAN's current configuration and its version (needed to change it)."""
    return bridge.ran.get_config()


@operation()
def check_ran_config(
    bridge: Bridge, text: Annotated[str, Field(description="Complete proposed configuration")]
) -> ConfigCheck:
    """Validate a proposed RAN configuration and show its diff. Changes nothing."""
    return bridge.ran.check_config(text)


@operation()
def get_ran_health(bridge: Bridge) -> RanHealth:
    """Whether the RAN function is running, as far as the adapter can tell."""
    return bridge.ran.health()


@operation(risk=Risk.DISRUPTIVE, resource="ran")
def apply_ran_config(
    bridge: Bridge,
    text: Annotated[str, Field(description="Complete new configuration")],
    expected_version: Annotated[
        str, Field(description="`version` from get_ran_config; guards against lost updates")
    ],
) -> RanConfig:
    """Replace the RAN configuration. Takes effect after restart_ran. Reversible with
    rollback_ran_config."""
    return bridge.ran.apply_config(text, expected_version)


@operation(risk=Risk.DISRUPTIVE, resource="ran")
def rollback_ran_config(bridge: Bridge) -> RanConfig:
    """Restore the RAN configuration from before the last change."""
    return bridge.ran.rollback()


@operation(risk=Risk.DISRUPTIVE, resource="ran")
def restart_ran(bridge: Bridge) -> ActionResult:
    """Restart the RAN function so a configuration change takes effect. UEs disconnect."""
    return bridge.ran.restart()


# ------------------------------------------------------------------ knowledge


@operation()
def get_technique(
    bridge: Bridge,
    technique_id: Annotated[str, Field(description='MITRE FiGHT ID, e.g. "FGT1588"')],
) -> Technique | None:
    """A MITRE FiGHT technique by ID (null if unknown)."""
    return bridge.knowledge.technique(technique_id)


@operation()
def search_techniques(
    bridge: Bridge,
    text: Annotated[str, Field(description="Description of the observed threat or behavior")],
    top_k: Annotated[int, Field(ge=1, le=20)] = 5,
) -> list[ScoredTechnique]:
    """MITRE FiGHT techniques most relevant to a description, best first."""
    return bridge.knowledge.search(text, top_k)
