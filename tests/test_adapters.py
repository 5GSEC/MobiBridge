"""Contract tests: every adapter of a capability must behave the same way."""

import pytest

from mobibridge import ConflictError
from mobibridge.adapters.oai import OaiRanController
from mobibridge.adapters.ranconfig import InvalidConfigError, libconfig_problems
from mobibridge.adapters.sim import SimRanController, SimTelemetryStore, SimXAppManager
from mobibridge.adapters.sim.telemetry import data_dir
from mobibridge.models import XAppState
from mobibridge.ports import RanController, TelemetryStore, ThreatKnowledge, XAppManager

SAMPLE_CONF = (data_dir() / "gnb-cu.conf").read_text()


@pytest.fixture(params=["sim", "oai"])
def ran(request, tmp_path):
    if request.param == "sim":
        return SimRanController()
    path = tmp_path / "gnb-cu.conf"
    path.write_text(SAMPLE_CONF)
    script = tmp_path / "restart.sh"
    script.write_text("#!/bin/sh\necho restarting $1\n")
    script.chmod(0o755)
    return OaiRanController(path, restart_commands=[["./restart.sh", "cu"]])


def test_implements_protocols(ran, knowledge):
    assert isinstance(SimTelemetryStore(), TelemetryStore)
    assert isinstance(SimXAppManager(), XAppManager)
    assert isinstance(ran, RanController)
    assert isinstance(knowledge, ThreatKnowledge)


def test_ran_config_change_and_rollback(ran):
    original = ran.get_config()
    assert original.text == SAMPLE_CONF
    edited = original.text.replace("tracking_area_code  =  0xa000;", "tracking_area_code = 0x1;")

    check = ran.check_config(edited)
    assert check.valid and "+    tracking_area_code = 0x1;" in check.diff
    assert ran.get_config().version == original.version  # check changes nothing

    applied = ran.apply_config(edited, original.version)
    assert applied.text == edited and applied.version != original.version

    with pytest.raises(ConflictError):  # stale version
        ran.apply_config(original.text, original.version)

    assert ran.rollback().text == SAMPLE_CONF
    with pytest.raises(ConflictError):  # nothing left to roll back
        ran.rollback()


def test_invalid_config_is_rejected(ran):
    current = ran.get_config()
    broken = current.text[: len(current.text) // 2]  # truncated
    assert not ran.check_config(broken).valid
    with pytest.raises(InvalidConfigError):
        ran.apply_config(broken, current.version)
    assert ran.get_config().text == SAMPLE_CONF


def test_restart(ran):
    result = ran.restart()
    assert result.ok, result


def test_oai_restart_failure_and_missing_command(tmp_path):
    path = tmp_path / "cu.conf"
    path.write_text(SAMPLE_CONF)
    assert not OaiRanController(path).restart().ok
    result = OaiRanController(path, [["sh", "-c", "echo boom >&2; exit 3"]]).restart()
    assert not result.ok and "exited with 3" in result.message and "boom" in result.logs
    assert not OaiRanController(path, [["/nonexistent/cmd"]]).restart().ok


def test_oai_write_keeps_file_mode_and_history(tmp_path):
    path = tmp_path / "cu.conf"
    path.write_text(SAMPLE_CONF)
    path.chmod(0o640)
    ran = OaiRanController(path)
    ran.apply_config(SAMPLE_CONF + "\n# edited\n", ran.get_config().version)
    assert oct(path.stat().st_mode & 0o777) == "0o640"
    assert len(list((tmp_path / "cu.conf.history").iterdir())) == 1


@pytest.mark.parametrize(
    "text,problem",
    [
        ("", "empty"),
        ("a = (1, 2;", "never closed"),
        ("a = 1);", "unexpected ')'"),
        ('name = "abc;', "unterminated string"),
    ],
)
def test_libconfig_problems(text, problem):
    assert any(problem in p for p in libconfig_problems(text))


def test_libconfig_ignores_brackets_in_comments_and_strings():
    assert libconfig_problems('a = "(";  # )\n// }\nb = { c = 1; };') == []


def test_sim_telemetry_filters_by_index():
    store = SimTelemetryStore()
    assert [f.msg_id for f in store.ue_flows([3, 1, 999])] == [1, 3]
    assert len(store.bs_flows()) == 3


def test_sim_telemetry_reads_a_custom_folder(tmp_path):
    (tmp_path / "bs_mobiflow.csv").write_text("BS;0;1;v2.1;SECSM;5;001;01;1;1000;1\n")
    store = SimTelemetryStore(tmp_path)
    assert [b.nr_cell_id for b in store.bs_flows()] == [5]
    assert store.ue_flows() == [] and store.events() == []


def test_sim_xapps_lifecycle():
    xapps = SimXAppManager()
    states = {s.name: s.state for s in xapps.services()}
    assert states["MobieXpert xApp"] is XAppState.RUNNING
    assert states["E2 Manager"] is XAppState.RUNNING

    assert xapps.undeploy("MobieXpert").ok
    states = {s.name: s.state for s in xapps.services()}
    assert states["MobieXpert xApp"] is XAppState.NOT_DEPLOYED

    assert xapps.deploy("MobieXpert xApp").ok
    assert not xapps.deploy("NoSuchApp").ok


def test_mitre_lookup_and_keyword_search(knowledge):
    t = knowledge.technique("fgt1588")
    assert t and t.tactics == ["Defense Evasion", "Collection"]
    assert knowledge.technique("FGT5018.001").tactics == ["Impact"]
    assert knowledge.technique("nope") is None

    hits = knowledge.search("UE uses null cipher, traffic can be sniffed")
    assert hits[0].technique.id == "FGT1588"
    assert knowledge.search("S-TMSI of another connected UE released")[0].technique.id == (
        "FGT1499.003"
    )
    assert knowledge.search("   ") == []


def test_mitre_semantic_search_uses_embedder_once(tmp_path):
    from mobibridge.adapters.mitre import FightKnowledge

    calls = []

    def embed(texts):
        calls.append(len(texts))
        return [[1.0, 0.0] if "cable" in t.lower() else [0.0, 1.0] for t in texts]

    k = FightKnowledge(
        __import__("pathlib").Path(__file__).parent / "fixtures" / "fight_sample.json", embed
    )
    assert k.search("cable cut", top_k=1)[0].technique.id == "FGT5018.001"
    k.search("cable again")
    assert calls == [3, 1, 1]  # corpus embedded once
