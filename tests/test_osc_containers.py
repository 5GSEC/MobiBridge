"""Host services that run as Docker containers (MobiFlow Agent), against a fake Docker API."""

import logging
import re
from datetime import datetime, timedelta, timezone

import pytest

docker_errors = pytest.importorskip("docker.errors")
requests = pytest.importorskip("requests")

from mobibridge import Bridge, BridgeConfig  # noqa: E402
from mobibridge.adapters.osc import OscXAppManager  # noqa: E402
from mobibridge.adapters.osc.containers import (  # noqa: E402
    ContainerStatusReader,
    container_status,
    name_pattern,
    parse_time,
)
from mobibridge.config import OscSettings  # noqa: E402
from mobibridge.models import XAppState  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
AGENT = {"MobiFlow Agent": "mobiflow-agent"}


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f") + "789Z"  # nanoseconds, as Docker writes them


def inspect(status, started=None, finished=None, exit_code=0, restarts=0, health=None, created=0):
    state = {
        "Status": status,
        "ExitCode": exit_code,
        "StartedAt": iso(started) if started else "0001-01-01T00:00:00Z",
        "FinishedAt": iso(finished) if finished else "0001-01-01T00:00:00Z",
        "Health": {"Status": health} if health else None,
    }
    return {
        "Name": "/mobiflow-agent",
        "State": state,
        "RestartCount": restarts,
        "_created": created,
    }


def not_found(name):
    response = requests.Response()
    response.status_code = 404
    return docker_errors.NotFound(f"No such container: {name}", response=response)


class FakeDocker:
    """The two Docker API calls used: list containers by name filter, inspect by ID."""

    def __init__(self, containers=None, error=None, removed=()):
        # container name -> inspect output
        self.by_name = {n: {**info, "Name": f"/{n}"} for n, info in (containers or {}).items()}
        self.error = error
        self.removed = set(removed)  # listed, but gone by the time it is inspected
        self.calls = 0

    def containers(self, all=False, filters=None):  # noqa: A002 (Docker SDK's name)
        self.calls += 1
        if self.error:
            raise self.error
        pattern = re.compile(filters["name"])  # Docker matches names with a leading "/"
        return [
            {"Id": n, "Names": [f"/{n}"], "State": i["State"]["Status"], "Created": i["_created"]}
            for n, i in self.by_name.items()
            if pattern.search(f"/{n}")
        ]

    def inspect_container(self, container_id):
        if container_id in self.removed or container_id not in self.by_name:
            raise not_found(container_id)
        return self.by_name[container_id]


def read(fake, containers=AGENT):
    return ContainerStatusReader(containers, api=fake).statuses(NOW)


# ------------------------------------------------------------------ states


def test_running_agent():
    fake = FakeDocker(
        {"mobiflow-agent": inspect("running", NOW - timedelta(minutes=95), restarts=2)}
    )
    [agent] = read(fake)
    assert agent.model_dump() == {
        "name": "MobiFlow Agent",
        "state": XAppState.RUNNING,
        "reason": "Running",
        "pod": "mobiflow-agent",
        "ready": "1/1",
        "restarts": 2,
        "age": "95m",
    }


def test_missing_container_is_not_deployed():
    [agent] = read(FakeDocker())
    assert agent.state is XAppState.NOT_DEPLOYED


def test_exited_shows_exit_code_and_time_since_it_stopped():
    info = inspect(
        "exited",
        NOW - timedelta(days=30),
        NOW - timedelta(minutes=5),
        exit_code=137,
        health="unhealthy",
    )  # the last health check is kept after exit; ignore it
    agent = container_status("MobiFlow Agent", info, NOW)
    assert (agent.state, agent.reason, agent.ready, agent.age) == (
        XAppState.FAILED,
        "Exited (137)",
        "0/1",
        "5m",
    )


@pytest.mark.parametrize(
    "status,health,reason,state",
    [
        ("running", "healthy", "Running", XAppState.RUNNING),
        ("running", "unhealthy", "Unhealthy", XAppState.FAILED),
        ("running", "starting", "Starting", XAppState.PENDING),
        ("restarting", None, "Restarting", XAppState.FAILED),
        ("created", None, "Created", XAppState.PENDING),
        ("paused", None, "Paused", XAppState.UNKNOWN),
        ("dead", None, "Dead", XAppState.FAILED),
    ],
)
def test_container_states(status, health, reason, state):
    info = inspect(status, NOW - timedelta(hours=1), health=health)
    agent = container_status("MobiFlow Agent", info, NOW)
    assert (agent.reason, agent.state) == (reason, state)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-11-09T20:42:56.998690786Z", datetime(2026, 11, 9, 20, 42, 56, 998690, timezone.utc)),
        ("2026-11-09T15:30:54-05:00", datetime(2026, 11, 9, 20, 30, 54, tzinfo=timezone.utc)),
        ("0001-01-01T00:00:00Z", None),
        ("", None),
        ("garbage", None),
    ],
)
def test_parse_docker_time(value, expected):
    assert parse_time(value) == expected


# ---------------------------------------------------------------- matching


def test_numbered_instance_is_found():
    # The deployed agent is named mobiflow-agent-0, not mobiflow-agent.
    fake = FakeDocker(
        {"mobiflow-agent-0": inspect("running", NOW - timedelta(seconds=11), health="healthy")}
    )
    [agent] = read(fake)
    assert (agent.state, agent.reason, agent.pod, agent.age) == (
        XAppState.RUNNING,
        "Running",
        "mobiflow-agent-0",
        "11s",
    )


@pytest.mark.parametrize(
    "other", ["mobiflow-agent-builder", "old-mobiflow-agent", "mobiflow-agentx"]
)
def test_similar_names_do_not_match(other):
    [agent] = read(FakeDocker({other: inspect("running", NOW - timedelta(hours=1))}))
    assert agent.state is XAppState.NOT_DEPLOYED


def test_running_instance_beats_a_newer_stopped_one():
    fake = FakeDocker(
        {
            "mobiflow-agent-0": inspect("running", NOW - timedelta(days=2), created=100),
            "mobiflow-agent-1": inspect(
                "exited", NOW - timedelta(hours=2), NOW - timedelta(hours=1), created=200
            ),
        }
    )
    assert read(fake)[0].pod == "mobiflow-agent-0"


def test_newest_instance_wins_among_equals():
    fake = FakeDocker(
        {
            "mobiflow-agent": inspect(
                "exited", NOW - timedelta(days=9), NOW - timedelta(days=8), created=100
            ),
            "mobiflow-agent-0": inspect(
                "exited", NOW - timedelta(days=2), NOW - timedelta(days=1), created=200
            ),
        }
    )
    assert read(fake)[0].pod == "mobiflow-agent-0"


def test_container_removed_while_reading_is_not_deployed():
    fake = FakeDocker({"mobiflow-agent-0": inspect("running", NOW)}, removed={"mobiflow-agent-0"})
    assert read(fake)[0].state is XAppState.NOT_DEPLOYED


def test_name_pattern():
    assert name_pattern("mobiflow-agent") == r"^/mobiflow\-agent(-[0-9]+)?$"


# ---------------------------------------------------------- independence


def test_unreachable_docker_is_reported_not_raised(caplog):
    error = docker_errors.DockerException(
        "Error while fetching server API version: ('Connection aborted.', "
        "PermissionError(13, 'Permission denied'))"
    )
    reader = ContainerStatusReader(AGENT, api=FakeDocker(error=error))
    with caplog.at_level(logging.WARNING):
        [agent] = reader.statuses(NOW)
        reader.statuses(NOW)  # same error again: not logged twice
    assert (agent.state, agent.reason) == (XAppState.UNKNOWN, "Unreachable")
    warnings = [r for r in caplog.records if "Docker" in r.getMessage()]
    assert len(warnings) == 1
    assert "docker group" in warnings[0].getMessage()


def test_reconnects_after_an_error():
    reader = ContainerStatusReader(AGENT, api=FakeDocker(error=ConnectionError("down")))
    reader.statuses(NOW)
    reconnected = FakeDocker({"mobiflow-agent": inspect("running", NOW - timedelta(hours=2))})
    reader._connect = lambda: reconnected
    [agent] = reader.statuses(NOW)
    assert agent.state is XAppState.RUNNING


def test_no_containers_configured_never_touches_docker():
    fake = FakeDocker()
    assert ContainerStatusReader({}, api=fake).statuses(NOW) == []
    assert fake.calls == 0


def test_agent_is_listed_after_cluster_services():
    from mobibridge.models import DEFAULT_XAPPS

    class NoPods:
        def list_namespaced_pod(self, namespace, label_selector=None, _request_timeout=None):
            from kubernetes.client import V1PodList

            return V1PodList(items=[])

    fake = FakeDocker({"mobiflow-agent": inspect("running", NOW - timedelta(days=1))})
    services = OscXAppManager(
        OscSettings(), list(DEFAULT_XAPPS), api=NoPods(), docker_api=fake
    ).services()
    assert [s.name for s in services][-1] == "MobiFlow Agent"
    assert services[-1].state is XAppState.RUNNING


def test_docker_host_from_env():
    cfg = BridgeConfig.from_env({"MOBIBRIDGE_DOCKER_HOST": "ssh://ran-host"})
    assert cfg.osc.docker_host == "ssh://ran-host"
    assert (
        Bridge.from_config(cfg.model_copy(update={"xapps": "osc"})).xapps.containers.docker_host
        == "ssh://ran-host"
    )
