"""`Bridge`: the one object callers hold. It wires adapters to capabilities and
runs operations with the safety rules applied."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from pydantic_core import to_jsonable_python

from .config import BridgeConfig
from .models import (
    DEFAULT_XAPPS,
    ActionResult,
    CpEventPage,
    CpNodeOverview,
    Event,
    Network,
    base_stations,
    build_network,
)
from .ops import REGISTRY, Operation
from .ports import (
    ControlPlaneStore,
    NotConfiguredError,
    RanController,
    TelemetryStore,
    ThreatKnowledge,
    XAppManager,
)
from .safety import ApprovalRequired, ApprovalStore, AuditLog, Risk

CP_PAGE_DEFAULT = 500
CP_PAGE_MAX = 2000


class Bridge:
    def __init__(
        self,
        *,
        telemetry: TelemetryStore,
        xapps: XAppManager,
        ran: RanController | None = None,
        knowledge: ThreatKnowledge | None = None,
        control_plane: ControlPlaneStore | None = None,
        audit: AuditLog | None = None,
        approvals: ApprovalStore | None = None,
    ):
        self.telemetry = telemetry
        self.xapps = xapps
        self._ran = ran
        self._knowledge = knowledge
        self._control_plane = control_plane
        self.audit = audit or AuditLog()
        self.approvals = approvals or ApprovalStore()
        self._locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    # ------------------------------------------------------------ construction

    @classmethod
    def from_config(cls, config: BridgeConfig | None = None) -> Bridge:
        """Build adapters for a profile. Adapters are imported lazily, so optional
        dependencies (redis, kubernetes, sentence-transformers) are only needed
        when the profile uses them."""
        cfg = config or BridgeConfig.from_env()

        if cfg.telemetry == "sim":
            from .adapters.sim import SimTelemetryStore

            telemetry: TelemetryStore = SimTelemetryStore(cfg.sim_data_dir)
            control_plane: ControlPlaneStore | None = None  # no sample data yet
        else:
            from .adapters.osc import OscControlPlaneStore, OscTelemetryStore

            telemetry = OscTelemetryStore(cfg.osc)
            control_plane = OscControlPlaneStore(cfg.osc)

        if cfg.xapps == "sim":
            from .adapters.sim import SimXAppManager

            xapps: XAppManager = SimXAppManager(cfg.sim_data_dir)
        else:
            from .adapters.osc import OscXAppManager

            xapps = OscXAppManager(cfg.osc, list(DEFAULT_XAPPS), cfg.xapp_root)

        ran: RanController | None = None
        if cfg.ran == "sim":
            from .adapters.sim import SimRanController

            ran = SimRanController(cfg.sim_data_dir)
        elif cfg.ran == "oai":
            from .adapters.oai import OaiRanController

            if cfg.oai.config_path is None:
                raise NotConfiguredError(
                    "ran=oai needs oai.config_path (MOBIBRIDGE_OAI_CONFIG_PATH)"
                )
            ran = OaiRanController(
                cfg.oai.config_path, cfg.oai.restart_commands, cfg.oai.workdir, cfg.oai.timeout_s
            )
        elif cfg.ran == "ocudu":
            from .adapters.ocudu import OcuduRanController

            ran = OcuduRanController()

        knowledge: ThreatKnowledge | None = None
        if cfg.knowledge == "mitre" and cfg.mitre.fight_json is not None:
            from .adapters.mitre import FightKnowledge, SentenceTransformerEmbedder

            embedder = (
                SentenceTransformerEmbedder(cfg.mitre.embedding_model)
                if cfg.mitre.semantic
                else None
            )
            knowledge = FightKnowledge(cfg.mitre.fight_json, embedder)

        return cls(
            telemetry=telemetry,
            xapps=xapps,
            ran=ran,
            knowledge=knowledge,
            control_plane=control_plane,
            audit=AuditLog(cfg.audit_log),
        )

    # ------------------------------------------------------------ capabilities

    @property
    def ran(self) -> RanController:
        if self._ran is None:
            raise NotConfiguredError("no RAN adapter is configured")
        return self._ran

    @property
    def knowledge(self) -> ThreatKnowledge:
        if self._knowledge is None:
            raise NotConfiguredError("no threat knowledge source is configured (set fight_json)")
        return self._knowledge

    def network(self) -> Network:
        return build_network(self.telemetry.bs_flows(), self.telemetry.ue_flows())

    def events(self, network: Network | None = None) -> list[Event]:
        """All events, with `active` set: is the UE still attached to a connected cell?"""
        active = (network or self.network()).active_ue_keys()
        return [
            e.model_copy(update={"active": (e.cell_id, e.ue_id) in active})
            for e in self.telemetry.events()
        ]

    # ------------------------------------------------- control-plane telemetry

    @property
    def control_plane(self) -> ControlPlaneStore:
        if self._control_plane is None:
            raise NotConfiguredError("control-plane telemetry is not available in simulation mode")
        return self._control_plane

    def cp_overview(self) -> list[CpNodeOverview]:
        """Every E2 node with a control-plane subscription, its stream and UE contexts."""
        cp = self.control_plane
        return [
            CpNodeOverview(node=n, stream=cp.stream(n.me_id), ues=cp.ue_contexts(n.me_id))
            for n in cp.nodes()
        ]

    def cp_events(
        self, node: str, after: int | None = None, limit: int = CP_PAGE_DEFAULT
    ) -> CpEventPage:
        """A page of one node's events, oldest first.

        Without `after`: the newest `limit` events. With `after` (the last index
        the caller has): the events after it, up to `limit`; `more` says whether
        to ask again. Events the caller never got because they were deleted first
        are counted in `missed`. If `after` is past the newest event, the stream
        was reset (SDL cleared); the newest events are returned with `reset` set.
        """
        cp = self.control_plane
        limit = max(1, min(limit, CP_PAGE_MAX))
        stream = cp.stream(node)
        if stream is None:
            raise LookupError(f"no control-plane stream for E2 node {node!r}")
        head, low = stream.head, stream.low
        reset = after is not None and after > head
        if after is None or reset:
            first, missed = max(low, head - limit + 1), 0
        else:
            first = max(after + 1, low)
            missed = max(0, low - (after + 1))
        last = min(head, first + limit - 1)
        events = cp.events(node, first, last)
        return CpEventPage(
            node=node,
            head=head,
            low=low,
            dropped=stream.dropped,
            lost=stream.lost,
            events=events,
            base_stations=base_stations(events),
            more=last < head,
            missed=missed,
            reset=reset,
        )

    # -------------------------------------------------------------- operations

    @staticmethod
    def operations(max_risk: Risk = Risk.DISRUPTIVE) -> list[Operation]:
        return [op for op in REGISTRY.values() if op.risk.level <= max_risk.level]

    def run(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        actor: str,
        approval_id: str | None = None,
    ) -> Any:
        """Validate and run an operation as `actor`.

        Disruptive operations raise `ApprovalRequired` until a person approves the
        request (`bridge.approvals.approve(id, approver)`); then call again with
        `approval_id`. Writes and disruptive operations are audited.
        """
        op = REGISTRY.get(name)
        if op is None:
            raise KeyError(f"unknown operation: {name}")
        params = op.params.model_validate(args or {})
        call_args = params.model_dump(mode="json")

        if op.risk is Risk.READ:
            return op.fn(self, **dict(params))

        approval = None
        if op.risk is Risk.DISRUPTIVE:
            if approval_id is None:
                raise ApprovalRequired(
                    self.approvals.request(op.name, call_args, actor, op.summary(call_args))
                )
            approval = self.approvals.consume(approval_id, op.name, call_args)

        with self._locks[op.resource or op.name]:
            try:
                result = op.fn(self, **dict(params))
            except Exception as e:
                self.audit.record(
                    actor=actor,
                    operation=op.name,
                    risk=op.risk.value,
                    args=call_args,
                    ok=False,
                    error=f"{type(e).__name__}: {e}",
                    approval_id=approval_id,
                    approved_by=approval.decided_by if approval else None,
                )
                raise
        ok = result.ok if isinstance(result, ActionResult) else True
        self.audit.record(
            actor=actor,
            operation=op.name,
            risk=op.risk.value,
            args=call_args,
            ok=ok,
            result=str(to_jsonable_python(result))[:500],
            approval_id=approval_id,
            approved_by=approval.decided_by if approval else None,
        )
        return result
