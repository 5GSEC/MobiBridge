# MobiBridge

The bridge layer between 5GSEC applications and O-RAN environments.

[5GNAPP](https://github.com/5GSEC/5GNAPP) (dashboard) and
[MobiLLM](https://github.com/5GSEC/MobiLLM) (LLM security agents) both need to read
network telemetry, manage xApps, inspect and tune the RAN, and look up threat
knowledge. MobiBridge is the one place that does this, behind interfaces that don't
change when the environment does.

```
      5GNAPP backend (REST)            MobiLLM agents (LangChain tools)
                 \                        /
        ┌──────────────────────────────────────────┐
        │ Operations catalog   (mobibridge.ops)     │  one typed definition per action:
        │                                           │  parameters, description, risk tier
        ├──────────────────────────────────────────┤
        │ Safety  (mobibridge.safety)               │  approvals · audit log · locks
        ├──────────────────────────────────────────┤
        │ Capabilities  (mobibridge.ports)          │
        │  TelemetryStore  XAppManager              │
        │  RanController   ThreatKnowledge          │
        ├──────────┬──────────┬─────────┬──────────┤
        │ osc      │ oai      │ ocudu   │ sim      │  adapters, chosen per profile
        │ RIC SDL, │ CU config│         │ sample   │  + mitre (FiGHT)
        │ k8s      │ + restart│         │ data     │
        └──────────┴──────────┴─────────┴──────────┘
```

## Capabilities and adapters

| Capability | What it does | Adapters |
| --- | --- | --- |
| `TelemetryStore` | UE/BS MobiFlow records and xApp security events | `sim` ✅, `osc` (SDL via Redis) 🚧 |
| `ControlPlaneStore` | E2SM-CP control-plane telemetry: E2 nodes, event streams, UE contexts | `osc` (SDL via Redis) ✅; none in `sim` yet |
| `KpmStore` | E2SM-KPM measurements: E2 nodes, subscriptions, records per granularity period | `osc` (SDL via Redis) ✅; none in `sim` yet |
| `XAppManager` | xApp catalog, pod status, build / deploy / undeploy | `sim` ✅, `osc` (Kubernetes + Docker APIs): status ✅, build / deploy 🚧 |
| `RanController` | read, validate, apply and roll back config; restart; health | `sim` ✅, `oai` ✅, `ocudu` 🚧 |
| `ThreatKnowledge` | MITRE FiGHT techniques: lookup and search | `mitre` ✅ (keyword; semantic with the `semantic` extra) |

✅ implemented · 🚧 planned (stubs raise `NotImplementedError`)

## Install

```bash
pip install -e ".[dev]"            # from a checkout; extras: osc, semantic, langchain
```

Requires Python 3.10+.

## Usage

```python
from mobibridge import Bridge, ApprovalRequired

bridge = Bridge.from_config()  # profile from MOBIBRIDGE_* env vars (default: sim)

# Typed reads
network = bridge.network()  # cells and attached UEs
events = bridge.run("list_events", {"active_only": True, "limit": 20}, actor="dashboard")

# Disruptive actions need a human approval bound to the exact arguments
try:
    bridge.run("restart_ran", actor="mobillm")
except ApprovalRequired as e:
    request_id = e.request.id  # show e.request.summary to a person
bridge.approvals.approve(request_id, "alice")  # e.g. from the 5GNAPP UI
bridge.run("restart_ran", actor="mobillm", approval_id=request_id)
```

For MobiLLM, generate LangChain tools from the same catalog:

```python
from mobibridge.frontends.langchain import langchain_tools

tools = langchain_tools(bridge, names=["list_events", "list_ue_flows", "search_techniques"])
```

Disruptive tools return `{"status": "approval_required", "approval_id": ...}` on the
first call and act only when called again with an approved `approval_id`.

### Operations

| Risk | Operations |
| --- | --- |
| read | `get_network`, `list_ue_flows`, `list_bs_flows`, `list_events`, `describe_telemetry`, `list_services`, `list_xapps`, `get_ran_config`, `check_ran_config`, `get_ran_health`, `get_technique`, `search_techniques` |
| write (audited) | `build_xapp` |
| disruptive (approval + audit) | `deploy_xapp`, `undeploy_xapp`, `apply_ran_config`, `rollback_ran_config`, `restart_ran` |

Read results are bounded (`limit`, filters by UE / cell / source) so they fit in an
LLM's context. RAN config changes carry the `version` they were based on, so a change
made from a stale read is rejected instead of overwriting someone else's edit.

## Configuration

| Variable | Values / meaning |
| --- | --- |
| `MOBIBRIDGE_TELEMETRY`, `MOBIBRIDGE_XAPPS` | `sim` (default) or `osc`. `SIMULATION_MODE=false` also selects `osc` |
| `MOBIBRIDGE_RAN` | `sim` (default), `oai`, `ocudu` or `none` |
| `MOBIBRIDGE_OAI_CONFIG_PATH` | OAI CU config file (falls back to `OAI_RAN_CU_CONFIG_PATH`) |
| `MOBIBRIDGE_OAI_RESTART` | `;`-separated restart commands, run without a shell in the config's folder |
| `MOBIBRIDGE_XAPP_ROOT` | Where xApps are cloned (falls back to `XAPP_ROOT_PATH`) |
| `MOBIBRIDGE_FIGHT_JSON` | MITRE FiGHT JSON export; knowledge is disabled without it |
| `MOBIBRIDGE_SEMANTIC_SEARCH` | `true` to rank with sentence-transformers (extra `semantic`) |
| `MOBIBRIDGE_AUDIT_LOG` | JSON-lines audit file (memory only if unset) |
| `MOBIBRIDGE_SIM_DATA_DIR` | Your own sample data instead of the bundled set |
| `MOBIBRIDGE_KUBECONFIG` | kubeconfig for the `osc` profile (see below) |
| `MOBIBRIDGE_SDL_HOST` | SDL (dbaas Redis) as `host` or `host:port`; found automatically if unset (see below) |
| `MOBIBRIDGE_DOCKER_HOST` | Docker daemon for host containers, e.g. `ssh://user@ran-host` (see below) |

Or build a `BridgeConfig` in code.

### O-RAN SC cluster access

The `osc` profile reads pod status from the Kubernetes API with the `kubernetes`
package (`pip install "mobibridge[osc]"`); no `kubectl` binary or shell is involved.
Pods are found by their `app` label: `app=ricplt-e2mgr` for the E2 manager and
`app=<namespace>-<chart name>` for xApps, e.g. `app=ricxapp-mobiexpert-xapp`. Add
platform services to report with `OscSettings.platform_services`.

Credentials, first match wins:

1. `MOBIBRIDGE_KUBECONFIG`, which must be readable;
2. the pod's service account, when MobiBridge runs inside the cluster;
3. the first readable file in `$KUBECONFIG`, then `~/.kube/config`.

Unreadable `$KUBECONFIG` entries are skipped with a warning. This covers machines
where a system-wide `KUBECONFIG=/root/.kube/config` is set but other users have
their own working `~/.kube/config`.

Reading status needs only `get` and `list` on pods in `ricplt` and `ricxapp`; a
read-only service account is safer than the cluster-admin kubeconfig.

Services that run as Docker containers outside the cluster, such as the MobiFlow
Agent next to the gNB, are read from the Docker Engine API (`docker` package):
`OscSettings.host_containers` maps display names to container names (default
`{"MobiFlow Agent": "mobiflow-agent"}`). A name also matches numbered instances
such as `mobiflow-agent-0`; when several exist, a running one is reported, else the
newest. The daemon is `MOBIBRIDGE_DOCKER_HOST`,
else `$DOCKER_HOST`, else the local socket, which needs the `docker` group. This
check is independent of Kubernetes: if Docker cannot be reached, these services are
reported as `Unreachable` (logged once per new error) and cluster services still show.

### SDL (control-plane and KPM telemetry)

`ControlPlaneStore` reads the SDL namespace `E2SM-CP` straight from the dbaas
Redis with `redis-py`, using only read commands (GET, MGET, SMEMBERS, SCAN). SDL
keys are stored as `{E2SM-CP},<key>`. A page of events costs one round trip for
the stream and one `MGET`, instead of a `kubectl exec ... sdlcli` per key.

The address, first match wins:

1. `MOBIBRIDGE_SDL_HOST`;
2. inside the cluster, the service name `service-ricplt-dbaas-tcp.ricplt`;
3. outside it, the ready pod behind that service, from the Kubernetes API. The
   service is headless, so the pod IP is used; it is reachable from the cluster's
   nodes. This needs `get` on endpoints in `ricplt`. After a connection error the
   address is looked up again, so a restarted dbaas pod is found.

`Bridge.cp_events(node, after=None, limit=500)` pages through a node's events:
without `after` it returns the newest ones; with the last index the caller has,
the ones after it (`more` says whether to ask again). `missed` counts events
deleted before they were read, and `reset` says the stream restarted (for
example, SDL was cleared). Base stations are the gNB-DU / gNB-CU pairs of the F1
link, keyed by their IP addresses, with the DU ID and names from F1 Setup.

`Bridge.ran_overview()` is the dashboard's view of the same data: base stations (one
per E2 node) with their UEs. A base station is active while its node record exists
with an `active` subscription. A UE is `connected` until F1AP releases it, and
`unknown` if its base station is no longer active (`idle` is reserved). Its identity
comes from its registration request. In simulation mode the view is built from the
legacy MobiFlow sample data.

`KpmStore` reads `E2SM-KPM` the same way. `Bridge.kpm_series(node, window_ms=None,
after_ms=None)` returns a node's records in a window that ends at its newest
record, not at the current time, so a node that stopped reporting still shows its
last measurements. The window defaults to ten reporting periods and is at most
1800 granularity periods. With `after_ms` (the newest record the caller has), only
newer records are read; `reset` says the records were cleared.

## Development

```bash
pytest                      # contract tests run every adapter through the same checks
ruff check . && ruff format --check .
```

Adding an environment means writing an adapter for one of the protocols in
`mobibridge/ports.py` and adding it to the contract tests in `tests/test_adapters.py`.

## Roadmap

1. **O-RAN SC adapters**: pod status from the Kubernetes API (done); E2SM-CP
   control-plane telemetry and E2SM-KPM measurements read directly from the dbaas
   Redis service (done); the
   legacy MobiFlow namespaces and xApp events on the same reader; xApp
   build/deploy as jobs with logs.
2. **5GNAPP backend** on MobiBridge, with a background collector serving cached
   network data to the dashboard, and an approvals view in the UI.
3. **MobiLLM** tools generated from the catalog, replacing `MobiLLM/tools/*_apis.py`.
4. **OCUDU** RAN adapter (see 5GSEC/ocudu-config) and per-adapter allowlists of
   tunable parameters.
5. Optional: run MobiBridge as its own service (REST + MCP) when the apps and the
   environments run on different hosts.

## License

Apache 2.0
