"""OSC xApp/service status from Kubernetes pods, against a fake API (no cluster needed)."""

import os
from datetime import datetime, timedelta, timezone

import pytest

k8s = pytest.importorskip("kubernetes.client")

from mobibridge import Bridge, BridgeConfig, NotConfiguredError  # noqa: E402
from mobibridge.adapters.osc import KubeError, OscXAppManager  # noqa: E402
from mobibridge.adapters.osc.kube import kubeconfig_path  # noqa: E402
from mobibridge.adapters.osc.pods import human_age, pod_reason, reason_state  # noqa: E402
from mobibridge.config import OscSettings  # noqa: E402
from mobibridge.models import DEFAULT_XAPPS, XAppState  # noqa: E402

NOW = datetime.now(timezone.utc)


def container(ready=True, restarts=0, waiting=None, terminated=None, exit_code=1):
    state = k8s.V1ContainerState(
        running=None if waiting or terminated else k8s.V1ContainerStateRunning(),
        waiting=k8s.V1ContainerStateWaiting(reason=waiting) if waiting else None,
        terminated=(
            k8s.V1ContainerStateTerminated(reason=terminated, exit_code=exit_code)
            if terminated
            else None
        ),
    )
    return k8s.V1ContainerStatus(
        name="c", image="i", image_id="", ready=ready, restart_count=restarts, state=state
    )


def pod(
    app,
    name=None,
    age=timedelta(days=31),
    phase="Running",
    containers=None,
    deleting=False,
    init=None,
):
    containers = containers if containers is not None else [container()]
    created = NOW - age
    return k8s.V1Pod(
        metadata=k8s.V1ObjectMeta(
            name=name or f"{app}-abc12",
            labels={"app": app},
            creation_timestamp=created,
            deletion_timestamp=NOW if deleting else None,
        ),
        spec=k8s.V1PodSpec(
            containers=[k8s.V1Container(name=f"c{i}") for i in range(len(containers))]
        ),
        status=k8s.V1PodStatus(
            phase=phase,
            start_time=created,
            container_statuses=containers,
            init_container_statuses=init,
        ),
    )


class FakeCoreV1:
    def __init__(self, pods_by_namespace=None, error=None):
        self.pods = pods_by_namespace or {}
        self.error = error
        self.calls = []

    def list_namespaced_pod(self, namespace, label_selector=None, _request_timeout=None):
        self.calls.append((namespace, label_selector, _request_timeout))
        if self.error:
            raise self.error
        return k8s.V1PodList(items=self.pods.get(namespace, []))


class NoContainers:
    """Docker API stand-in: no containers exist."""

    def inspect_container(self, name):
        raise LookupError("not used")


def manager(api, settings=None):
    settings = settings or OscSettings(host_containers={})
    return OscXAppManager(settings, list(DEFAULT_XAPPS), api=api, docker_api=NoContainers())


def by_name(services):
    return {s.name: s for s in services}


# --------------------------------------------------------------- services


def test_reports_platform_and_xapps_from_labels():
    api = FakeCoreV1(
        {
            "ricplt": [
                pod(
                    "ricplt-e2mgr",
                    "deployment-ricplt-e2mgr-b988db566-tn6n8",
                    containers=[container(restarts=3)],
                )
            ],
            "ricxapp": [pod("ricxapp-mobiexpert-xapp", age=timedelta(minutes=40))],
        }
    )
    services = by_name(manager(api).services())

    e2 = services["E2 Manager"]
    assert (e2.state, e2.reason, e2.ready, e2.restarts, e2.age) == (
        XAppState.RUNNING,
        "Running",
        "1/1",
        3,
        "31d",
    )
    assert e2.pod == "deployment-ricplt-e2mgr-b988db566-tn6n8"
    assert services["MobieXpert xApp"].age == "40m"
    assert services["MobiWatch xApp"].state is XAppState.NOT_DEPLOYED
    assert services["MobiFlow Auditor xApp"].state is XAppState.NOT_DEPLOYED


def test_queries_each_namespace_once_by_label():
    api = FakeCoreV1()
    manager(api).services()
    assert api.calls == [
        ("ricplt", "app in (ricplt-e2mgr)", 10),
        (
            "ricxapp",
            "app in (ricxapp-mobiexpert-xapp,ricxapp-mobiflow-auditor,ricxapp-mobiwatch-xapp)",
            10,
        ),
    ]


def test_pods_of_other_apps_are_ignored():
    api = FakeCoreV1({"ricxapp": [pod("ricxapp-mobiexpert-xapp-old-chart")]})
    assert by_name(manager(api).services())["MobieXpert xApp"].state is XAppState.NOT_DEPLOYED


def test_rollout_reports_the_new_pod():
    api = FakeCoreV1(
        {
            "ricxapp": [
                pod("ricxapp-mobiwatch-xapp", "old", age=timedelta(days=2), deleting=True),
                pod(
                    "ricxapp-mobiwatch-xapp",
                    "new",
                    age=timedelta(seconds=5),
                    containers=[container(ready=False, waiting="ContainerCreating")],
                    phase="Pending",
                ),
            ]
        }
    )
    watch = by_name(manager(api).services())["MobiWatch xApp"]
    assert (watch.pod, watch.state, watch.reason, watch.ready) == (
        "new",
        XAppState.PENDING,
        "ContainerCreating",
        "0/1",
    )


def test_only_terminating_pod_is_pending():
    api = FakeCoreV1({"ricxapp": [pod("ricxapp-mobiwatch-xapp", deleting=True)]})
    watch = by_name(manager(api).services())["MobiWatch xApp"]
    assert (watch.state, watch.reason) == (XAppState.PENDING, "Terminating")


def test_crash_loop_is_failed():
    crashing = container(ready=False, restarts=12, waiting="CrashLoopBackOff")
    api = FakeCoreV1({"ricxapp": [pod("ricxapp-mobiexpert-xapp", containers=[crashing])]})
    expert = by_name(manager(api).services())["MobieXpert xApp"]
    assert (expert.state, expert.reason, expert.restarts) == (
        XAppState.FAILED,
        "CrashLoopBackOff",
        12,
    )


def test_platform_services_are_configurable():
    settings = OscSettings(
        platform_services={"E2 Manager": "ricplt-e2mgr", "E2 Termination": "ricplt-e2term-alpha"},
        host_containers={},
    )
    api = FakeCoreV1({"ricplt": [pod("ricplt-e2term-alpha")]})
    services = OscXAppManager(settings, [], api=api).services()
    assert [(s.name, s.state) for s in services] == [
        ("E2 Manager", XAppState.NOT_DEPLOYED),
        ("E2 Termination", XAppState.RUNNING),
    ]
    assert api.calls[0][1] == "app in (ricplt-e2mgr,ricplt-e2term-alpha)"


# ----------------------------------------------------------------- errors


def test_forbidden_explains_the_permission():
    api = FakeCoreV1(error=k8s.ApiException(status=403, reason="Forbidden"))
    with pytest.raises(KubeError, match="403 Forbidden.*get/list on pods"):
        manager(api).services()


def test_unreachable_api_says_so():
    api = FakeCoreV1(error=ConnectionRefusedError("[Errno 111] Connection refused"))
    with pytest.raises(KubeError, match="could not reach the Kubernetes API.*ricplt"):
        manager(api).services()


def test_lifecycle_actions_are_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        manager(FakeCoreV1()).deploy("MobieXpert")


def test_bridge_builds_without_a_cluster(tmp_path):
    # The client is created on first use, so startup does not need the cluster.
    cfg = BridgeConfig(xapps="osc", osc=OscSettings(kubeconfig=tmp_path / "missing"))
    bridge = Bridge.from_config(cfg)
    with pytest.raises(KubeError, match="not readable"):
        bridge.xapps.services()


# ------------------------------------------------------------- kubeconfig


def test_explicit_kubeconfig_wins(tmp_path):
    path = tmp_path / "config"
    path.write_text("")
    env = {"KUBERNETES_SERVICE_HOST": "10.0.0.1", "KUBECONFIG": "/elsewhere"}
    assert kubeconfig_path(OscSettings(kubeconfig=path), env) == path


def test_in_cluster_uses_service_account():
    assert kubeconfig_path(OscSettings(), {"KUBERNETES_SERVICE_HOST": "10.0.0.1"}) is None


def test_unreadable_kubeconfig_falls_back_to_home(tmp_path, caplog):
    root_only = tmp_path / "root-config"
    root_only.write_text("")
    root_only.chmod(0)
    home = tmp_path / "home"
    (home / ".kube").mkdir(parents=True)
    (home / ".kube" / "config").write_text("")
    env = {"KUBECONFIG": str(root_only), "HOME": str(home)}
    try:
        if os.access(root_only, os.R_OK):
            pytest.skip("running as root: file permissions are not enforced")
        assert kubeconfig_path(OscSettings(), env) == home / ".kube" / "config"
        assert "skipping KUBECONFIG entry" in caplog.text
    finally:
        root_only.chmod(0o600)


def test_kubeconfig_in_an_unenterable_directory_is_skipped(tmp_path, caplog):
    # /etc/environment on the lab machine sets KUBECONFIG=/root/.kube/config, and
    # /root cannot even be entered: checking the file must not raise.
    locked = tmp_path / "root"
    (locked / ".kube").mkdir(parents=True)
    (locked / ".kube" / "config").write_text("")
    home = tmp_path / "home"
    (home / ".kube").mkdir(parents=True)
    (home / ".kube" / "config").write_text("")
    locked.chmod(0)
    try:
        if os.access(locked, os.X_OK):
            pytest.skip("running as root: file permissions are not enforced")
        env = {"KUBECONFIG": str(locked / ".kube" / "config"), "HOME": str(home)}
        assert kubeconfig_path(OscSettings(), env) == home / ".kube" / "config"
        assert "skipping KUBECONFIG entry" in caplog.text
    finally:
        locked.chmod(0o700)


def test_config_errors_are_not_reported_as_unreachable(tmp_path):
    xapps = OscXAppManager(
        OscSettings(kubeconfig=tmp_path / "missing", host_containers={}), list(DEFAULT_XAPPS)
    )
    with pytest.raises(KubeError) as raised:
        xapps.services()
    assert "not readable" in str(raised.value)
    assert "could not reach" not in str(raised.value)


def test_no_kubeconfig_lists_what_was_tried(tmp_path):
    env = {"KUBECONFIG": str(tmp_path / "a"), "HOME": str(tmp_path)}
    with pytest.raises(KubeError, match=r"tried .*a, .*\.kube/config.*MOBIBRIDGE_KUBECONFIG"):
        kubeconfig_path(OscSettings(), env)


def test_missing_kubernetes_package_is_a_config_error(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_kubernetes(name, *args, **kwargs):
        if name == "kubernetes":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_kubernetes)
    with pytest.raises(NotConfiguredError, match=r"mobibridge\[osc\]"):
        OscXAppManager(OscSettings(), []).api  # noqa: B018


# ------------------------------------------------------------ pure helpers


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (45, "45s"),
        (119, "119s"),
        (200, "3m20s"),
        (300, "5m"),
        (95 * 60, "95m"),
        (5.5 * 3600, "5h30m"),
        (20 * 3600, "20h"),
        (4 * 86400 + 20 * 3600, "4d20h"),
        (31 * 86400, "31d"),
        (800 * 86400, "2y"),
        (-5, "0s"),
    ],
)
def test_human_age_matches_kubectl(seconds, expected):
    assert human_age(seconds) == expected


@pytest.mark.parametrize(
    "kwargs,reason,state",
    [
        ({}, "Running", XAppState.RUNNING),
        ({"phase": "Pending", "containers": []}, "Pending", XAppState.PENDING),
        (
            {"containers": [container(waiting="ImagePullBackOff")]},
            "ImagePullBackOff",
            XAppState.FAILED,
        ),
        ({"containers": [container(terminated="OOMKilled")]}, "OOMKilled", XAppState.FAILED),
        (
            {"containers": [container(terminated="Completed", exit_code=0)], "phase": "Succeeded"},
            "Completed",
            XAppState.FAILED,
        ),
        ({"phase": "Unknown", "containers": []}, "Unknown", XAppState.UNKNOWN),
        (
            {"init": [container(waiting="PodInitializing")], "containers": [], "phase": "Pending"},
            "Init:0/1",
            XAppState.PENDING,
        ),
        (
            {"init": [container(terminated="Error")], "containers": [], "phase": "Pending"},
            "Init:Error",
            XAppState.FAILED,
        ),
    ],
)
def test_pod_reason_and_state(kwargs, reason, state):
    p = pod("x", **kwargs)
    assert pod_reason(p) == reason
    assert reason_state(reason) is state
