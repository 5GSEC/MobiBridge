"""Which adapter serves each capability, and their settings.

Build it in code, or from environment variables with `BridgeConfig.from_env()`:

    MOBIBRIDGE_TELEMETRY = sim | osc
    MOBIBRIDGE_XAPPS     = sim | osc
    MOBIBRIDGE_RAN       = sim | oai | ocudu | none
    MOBIBRIDGE_KNOWLEDGE = mitre | none
    MOBIBRIDGE_OAI_CONFIG_PATH, MOBIBRIDGE_OAI_RESTART (";"-separated commands)
    MOBIBRIDGE_XAPP_ROOT, MOBIBRIDGE_FIGHT_JSON, MOBIBRIDGE_AUDIT_LOG
    MOBIBRIDGE_KUBECONFIG, MOBIBRIDGE_DOCKER_HOST (cluster and Docker access, osc profile)
    MOBIBRIDGE_SDL_HOST ("host" or "host:port"; SDL address, osc profile)

For compatibility with the 5GNAPP / MobiLLM setup, SIMULATION_MODE=false switches
telemetry and xApps to "osc", and XAPP_ROOT_PATH / OAI_RAN_CU_CONFIG_PATH are
used when the MOBIBRIDGE_ variables are unset.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class OscSettings(BaseModel):
    """O-RAN SC near-RT RIC."""

    sdl_host: str | None = Field(
        default=None,
        description="SDL (dbaas Redis) host. Unset: the cluster DNS name inside the cluster, "
        "else the pod behind `sdl_service`, found through the Kubernetes API",
    )
    sdl_port: int = 6379
    sdl_service: str = "service-ricplt-dbaas-tcp"
    cp_namespace: str = Field(
        default="E2SM-CP", description="SDL namespace of control-plane telemetry"
    )
    kpm_namespace: str = Field(default="E2SM-KPM", description="SDL namespace of KPM measurements")
    platform_namespace: str = "ricplt"
    xapp_namespace: str = "ricxapp"
    kubeconfig: Path | None = Field(
        default=None,
        description="Defaults to in-cluster credentials, then $KUBECONFIG, then ~/.kube/config",
    )
    platform_services: dict[str, str] = Field(
        default_factory=lambda: {"E2 Manager": "ricplt-e2mgr"},
        description="Display name -> `app` label of RIC platform pods to report",
    )
    host_containers: dict[str, str] = Field(
        default_factory=lambda: {"MobiFlow Agent": "mobiflow-agent"},
        description="Display name -> Docker container name of services outside the cluster",
    )
    docker_host: str | None = Field(
        default=None, description="Docker daemon URL; defaults to $DOCKER_HOST or the local socket"
    )
    request_timeout_s: float = 10


class OaiSettings(BaseModel):
    """OAI gNB-CU running from a config file (e.g. with docker compose)."""

    config_path: Path | None = None
    restart_commands: list[list[str]] = Field(
        default_factory=list,
        description="Commands run in order to restart the CU, e.g. [['./kill_gnb.sh'], "
        "['./run_gnb.sh']]",
    )
    workdir: Path | None = Field(default=None, description="Defaults to the config's folder")
    timeout_s: float = 300


class MitreSettings(BaseModel):
    fight_json: Path | None = None
    semantic: bool = Field(
        default=False, description="Use sentence-transformers embeddings (extra: semantic)"
    )
    embedding_model: str = "all-MiniLM-L6-v2"


class BridgeConfig(BaseModel):
    telemetry: Literal["sim", "osc"] = "sim"
    xapps: Literal["sim", "osc"] = "sim"
    ran: Literal["sim", "oai", "ocudu", "none"] = "sim"
    knowledge: Literal["mitre", "none"] = "mitre"

    sim_data_dir: Path | None = Field(default=None, description="Defaults to bundled sample data")
    xapp_root: Path = Path("xApp")
    audit_log: Path | None = Field(
        default=None, description="JSON-lines file; memory only if unset"
    )

    osc: OscSettings = Field(default_factory=OscSettings)
    oai: OaiSettings = Field(default_factory=OaiSettings)
    mitre: MitreSettings = Field(default_factory=MitreSettings)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BridgeConfig:
        env = os.environ if env is None else env

        def get(name: str, *fallbacks: str) -> str | None:
            for key in (f"MOBIBRIDGE_{name}", *fallbacks):
                if env.get(key):
                    return env[key]
            return None

        live = env.get("SIMULATION_MODE", "").lower() == "false"
        data: dict = {
            "telemetry": get("TELEMETRY") or ("osc" if live else "sim"),
            "xapps": get("XAPPS") or ("osc" if live else "sim"),
            "ran": get("RAN") or "sim",
            "knowledge": get("KNOWLEDGE") or "mitre",
        }
        if xapp_root := get("XAPP_ROOT", "XAPP_ROOT_PATH"):
            data["xapp_root"] = xapp_root
        if audit := get("AUDIT_LOG"):
            data["audit_log"] = audit
        if sim_dir := get("SIM_DATA_DIR"):
            data["sim_data_dir"] = sim_dir

        osc: dict = {}
        if kubeconfig := get("KUBECONFIG"):
            osc["kubeconfig"] = kubeconfig
        if docker_host := get("DOCKER_HOST"):
            osc["docker_host"] = docker_host
        if sdl := get("SDL_HOST"):
            host, sep, port = sdl.rpartition(":")
            if sep and port.isdigit():
                osc["sdl_host"], osc["sdl_port"] = host, int(port)
            else:
                osc["sdl_host"] = sdl
        data["osc"] = osc

        oai: dict = {}
        if path := get("OAI_CONFIG_PATH", "OAI_RAN_CU_CONFIG_PATH"):
            oai["config_path"] = path
        if restart := get("OAI_RESTART"):
            oai["restart_commands"] = [shlex.split(c) for c in restart.split(";") if c.strip()]
        data["oai"] = oai

        mitre: dict = {}
        if fight := get("FIGHT_JSON"):
            mitre["fight_json"] = fight
        if get("SEMANTIC_SEARCH") in ("1", "true"):
            mitre["semantic"] = True
        data["mitre"] = mitre
        return cls.model_validate(data)
