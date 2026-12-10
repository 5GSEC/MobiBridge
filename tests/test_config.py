from pathlib import Path

import pytest

from mobibridge import Bridge, BridgeConfig, NotConfiguredError
from mobibridge.adapters.oai import OaiRanController
from mobibridge.adapters.osc import OscTelemetryStore
from mobibridge.adapters.sim import SimRanController, SimTelemetryStore


def test_defaults_are_simulated():
    cfg = BridgeConfig.from_env({})
    assert (cfg.telemetry, cfg.xapps, cfg.ran, cfg.knowledge) == ("sim", "sim", "sim", "mitre")
    bridge = Bridge.from_config(cfg)
    assert isinstance(bridge.telemetry, SimTelemetryStore)
    assert isinstance(bridge.ran, SimRanController)


def test_legacy_5gnapp_variables():
    cfg = BridgeConfig.from_env(
        {
            "SIMULATION_MODE": "false",
            "XAPP_ROOT_PATH": "/opt/xApp",
            "OAI_RAN_CU_CONFIG_PATH": "/opt/cu.conf",
        }
    )
    assert (cfg.telemetry, cfg.xapps) == ("osc", "osc")
    assert cfg.xapp_root == Path("/opt/xApp")
    assert cfg.oai.config_path == Path("/opt/cu.conf")
    assert isinstance(Bridge.from_config(cfg).telemetry, OscTelemetryStore)


def test_mobibridge_variables_win(tmp_path):
    conf = tmp_path / "cu.conf"
    conf.write_text("a = 1;")
    cfg = BridgeConfig.from_env(
        {
            "SIMULATION_MODE": "false",
            "MOBIBRIDGE_TELEMETRY": "sim",
            "MOBIBRIDGE_RAN": "oai",
            "MOBIBRIDGE_OAI_CONFIG_PATH": str(conf),
            "OAI_RAN_CU_CONFIG_PATH": "/ignored",
            "MOBIBRIDGE_OAI_RESTART": "./kill_gnb.sh; ./run_gnb.sh --demo",
        }
    )
    assert cfg.telemetry == "sim" and cfg.xapps == "osc"
    assert cfg.oai.restart_commands == [["./kill_gnb.sh"], ["./run_gnb.sh", "--demo"]]
    ran = Bridge.from_config(cfg).ran
    assert isinstance(ran, OaiRanController) and ran.path == conf


def test_oai_without_a_config_path_fails_early():
    with pytest.raises(NotConfiguredError):
        Bridge.from_config(BridgeConfig(ran="oai"))


def test_knowledge_needs_a_fight_file():
    with pytest.raises(NotConfiguredError):
        Bridge.from_config(BridgeConfig()).knowledge  # noqa: B018
