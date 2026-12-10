import pytest

from mobibridge import ApprovalError, ApprovalRequired, Bridge, NotConfiguredError, Risk
from mobibridge.adapters.sim import SimTelemetryStore, SimXAppManager
from mobibridge.models import ActionResult, Event, Network
from mobibridge.ops import REGISTRY
from mobibridge.safety import ApprovalStore


def test_every_operation_is_documented_and_typed():
    for op in REGISTRY.values():
        assert op.description and op.params.model_json_schema()["type"] == "object"
    assert REGISTRY["restart_ran"].risk is Risk.DISRUPTIVE
    assert REGISTRY["build_xapp"].risk is Risk.WRITE
    schema = REGISTRY["list_events"].params.model_json_schema()
    assert schema["properties"]["limit"]["maximum"] == 500


def test_read_operations(bridge):
    net = bridge.run("get_network", actor="ui")
    assert isinstance(net, Network)
    assert all(ue.flows == [] for c in net.cells.values() for ue in c.ues.values())

    flows = bridge.run("list_ue_flows", {"ue_id": 54649, "limit": 5}, actor="ui")
    assert len(flows) == 5 and all(f.ue_id == 54649 for f in flows)
    assert [f.msg_id for f in flows] == sorted(f.msg_id for f in flows)

    events = bridge.run("list_events", {"source": "MobiWatch"}, actor="ui")
    assert events and all(isinstance(e, Event) for e in events)
    assert all(e.source.startswith("MobiWatch") for e in events)
    assert [e.timestamp for e in events] == sorted((e.timestamp for e in events), reverse=True)

    assert "rrc_state" in bridge.run("describe_telemetry", {"kind": "ue_flow"}, actor="ui")
    assert bridge.audit.recent() == []  # reads are not audited


def test_arguments_are_validated(bridge):
    with pytest.raises(ValueError):
        bridge.run("list_events", {"limit": 0}, actor="ui")
    with pytest.raises(ValueError):
        bridge.run("list_events", {"bogus": 1}, actor="ui")
    with pytest.raises(KeyError):
        bridge.run("drop_database", actor="ui")


def test_writes_are_audited(bridge):
    result = bridge.run("build_xapp", {"name": "MobieXpert"}, actor="alice")
    assert isinstance(result, ActionResult) and result.ok
    (rec,) = bridge.audit.recent()
    assert (rec.actor, rec.operation, rec.risk, rec.ok) == ("alice", "build_xapp", "write", True)


def test_disruptive_needs_an_approval_from_someone_else(bridge):
    args = {"name": "MobieXpert"}
    with pytest.raises(ApprovalRequired) as info:
        bridge.run("undeploy_xapp", args, actor="mobillm")
    req = info.value.request
    assert req.summary.startswith("undeploy_xapp")
    assert bridge.audit.recent() == []  # nothing happened yet

    with pytest.raises(ApprovalError):  # not approved yet
        bridge.run("undeploy_xapp", args, actor="mobillm", approval_id=req.id)
    with pytest.raises(ApprovalError):  # requester cannot approve itself
        bridge.approvals.approve(req.id, "mobillm")

    bridge.approvals.approve(req.id, "alice")
    with pytest.raises(ApprovalError):  # approval is bound to the arguments
        bridge.run("undeploy_xapp", {"name": "MobiWatch"}, actor="mobillm", approval_id=req.id)
    with pytest.raises(ApprovalError):  # ...and to the operation
        bridge.run("deploy_xapp", args, actor="mobillm", approval_id=req.id)

    assert bridge.run("undeploy_xapp", args, actor="mobillm", approval_id=req.id).ok
    (rec,) = bridge.audit.recent()
    assert (rec.actor, rec.approved_by, rec.approval_id) == ("mobillm", "alice", req.id)

    with pytest.raises(ApprovalError):  # single use
        bridge.run("undeploy_xapp", args, actor="mobillm", approval_id=req.id)


def test_repeated_requests_reuse_the_pending_one(bridge):
    ids = set()
    for _ in range(2):
        with pytest.raises(ApprovalRequired) as info:
            bridge.run("restart_ran", actor="mobillm")
        ids.add(info.value.request.id)
    assert len(ids) == 1 and len(bridge.approvals.pending()) == 1


def test_denied_and_expired_approvals():
    now = [1000.0]
    store = ApprovalStore(ttl_s=60, clock=lambda: now[0])
    denied = store.request("restart_ran", {}, "mobillm", "restart")
    store.deny(denied.id, "alice")
    with pytest.raises(ApprovalError):
        store.consume(denied.id, "restart_ran", {})

    late = store.request("rollback_ran_config", {}, "mobillm", "rollback")
    store.approve(late.id, "alice")
    now[0] += 61
    with pytest.raises(ApprovalError, match="expired"):
        store.consume(late.id, "rollback_ran_config", {})


def test_ran_change_flow(bridge):
    """What an agent does: read, check, request approval, apply, restart."""
    current = bridge.run("get_ran_config", actor="mobillm")
    edited = current.text.replace("0xa000", "0xa001")
    assert bridge.run("check_ran_config", {"text": edited}, actor="mobillm").valid

    args = {"text": edited, "expected_version": current.version}
    with pytest.raises(ApprovalRequired) as info:
        bridge.run("apply_ran_config", args, actor="mobillm")
    bridge.approvals.approve(info.value.request.id, "alice")
    applied = bridge.run(
        "apply_ran_config", args, actor="mobillm", approval_id=info.value.request.id
    )
    assert "0xa001" in applied.text


def test_failures_are_audited(bridge):
    current = bridge.run("get_ran_config", actor="mobillm")
    args = {"text": "broken = (", "expected_version": current.version}
    with pytest.raises(ApprovalRequired) as info:
        bridge.run("apply_ran_config", args, actor="mobillm")
    bridge.approvals.approve(info.value.request.id, "alice")
    with pytest.raises(ValueError):
        bridge.run("apply_ran_config", args, actor="mobillm", approval_id=info.value.request.id)
    (rec,) = bridge.audit.recent()
    assert not rec.ok and "InvalidConfigError" in rec.error


def test_missing_capabilities():
    bare = Bridge(telemetry=SimTelemetryStore(), xapps=SimXAppManager())
    with pytest.raises(NotConfiguredError):
        bare.run("get_ran_config", actor="ui")
    with pytest.raises(NotConfiguredError):
        bare.run("search_techniques", {"text": "x"}, actor="ui")


def test_audit_log_file(tmp_path, bridge):
    from mobibridge.safety import AuditLog

    bridge.audit = AuditLog(tmp_path / "audit.jsonl")
    bridge.run("build_xapp", {"name": "MobiWatch"}, actor="alice")
    assert '"operation": "build_xapp"' in (tmp_path / "audit.jsonl").read_text()
