import json

import pytest

pytest.importorskip("langchain_core")

from mobibridge.frontends.langchain import langchain_tools  # noqa: E402
from mobibridge.safety import Risk  # noqa: E402


def test_tools_mirror_the_catalog(bridge):
    tools = {t.name: t for t in langchain_tools(bridge)}
    assert {"list_events", "search_techniques", "restart_ran"} <= tools.keys()
    assert "approval_id" in tools["restart_ran"].args
    assert "approval_id" not in tools["list_events"].args
    assert "Requires human approval" in tools["apply_ran_config"].description

    read_only = {t.name for t in langchain_tools(bridge, max_risk=Risk.READ)}
    assert "restart_ran" not in read_only and "build_xapp" not in read_only
    with pytest.raises(KeyError):
        langchain_tools(bridge, names=["restart_ran"], max_risk=Risk.READ)


def test_read_tool_returns_json(bridge):
    (tool,) = langchain_tools(bridge, names=["list_events"])
    events = json.loads(tool.invoke({"ue_id": 54649, "limit": 2}))
    assert len(events) == 2 and all(e["ue_id"] == 54649 for e in events)


def test_disruptive_tool_waits_for_approval(bridge):
    (tool,) = langchain_tools(bridge, names=["undeploy_xapp"], actor="mobillm")
    first = json.loads(tool.invoke({"name": "MobiWatch"}))
    assert first["status"] == "approval_required"
    assert "MobiWatch xApp" in {s.name for s in bridge.xapps.services()}  # still running

    rejected = json.loads(tool.invoke({"name": "MobiWatch", "approval_id": first["approval_id"]}))
    assert rejected["status"] == "error" and "pending" in rejected["error"]

    bridge.approvals.approve(first["approval_id"], "alice")
    done = json.loads(tool.invoke({"name": "MobiWatch", "approval_id": first["approval_id"]}))
    assert done["ok"] is True


def test_errors_are_reported_to_the_agent(bridge):
    (tool,) = langchain_tools(bridge, names=["get_technique"])
    assert json.loads(tool.invoke({"technique_id": "FGT1588"}))["name"].startswith("Downgrade")
    assert json.loads(tool.invoke({"technique_id": "missing"})) is None
