"""E2SM-CP control-plane telemetry from SDL, against a fake Redis loaded with a
snapshot of a real cluster's `{E2SM-CP}` namespace (tests/fixtures/e2sm_cp.json)."""

import fnmatch
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

redis = pytest.importorskip("redis")

from mobibridge import Bridge, BridgeConfig, NotConfiguredError  # noqa: E402
from mobibridge.adapters.osc import KubeError, OscControlPlaneStore, SdlError  # noqa: E402
from mobibridge.adapters.osc.sdl import SdlReader, event_key, sdl_address  # noqa: E402
from mobibridge.adapters.sim import SimTelemetryStore, SimXAppManager  # noqa: E402
from mobibridge.config import OscSettings  # noqa: E402
from mobibridge.models import CpEvent, base_stations, identity_from_events  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "e2sm_cp.json"
NODE = "gnb_208_099_00bc614e"
NS = "{E2SM-CP},"


class FakeRedis:
    """The read commands the store uses, over a dict of SDL keys."""

    def __init__(self, data=None):
        raw = json.loads(FIXTURE.read_text()) if data is None else data
        self.strings = {k: json.dumps(v["string"]) for k, v in raw.items() if "string" in v}
        self.sets = {k: set(v["set"]) for k, v in raw.items() if "set" in v}
        self.calls = 0

    def get(self, key):
        self.calls += 1
        return self.strings.get(key)

    def mget(self, keys):
        self.calls += 1
        return [self.strings.get(k) for k in keys]

    def smembers(self, key):
        self.calls += 1
        return set(self.sets.get(key, set()))

    def scan_iter(self, match, count=None):
        self.calls += 1
        return [k for k in [*self.strings, *self.sets] if fnmatch.fnmatchcase(k, match)]

    def set_stream(self, **changes):
        key = f"{NS}stream:{NODE}"
        self.strings[key] = json.dumps({**json.loads(self.strings[key]), **changes})

    def delete(self, key):
        self.strings.pop(key, None)
        self.sets.pop(key, None)


@pytest.fixture
def fake():
    return FakeRedis()


@pytest.fixture
def store(fake):
    return OscControlPlaneStore(OscSettings(), client=fake)


@pytest.fixture
def bridge(store):
    return Bridge(telemetry=SimTelemetryStore(), xapps=SimXAppManager(), control_plane=store)


# ----------------------------------------------------------------- reading


def test_nodes_come_with_their_ran_function(store):
    [node] = store.nodes()
    assert node.me_id == NODE
    assert node.ran_function_id == 2
    assert node.status == "active"
    assert node.schema_version == "mobiflow/1.1"
    names = [a.name for a in node.attributes]
    assert "f1ap.gnb_du_ue_f1ap_id" in names and "ip.src" in names


def test_nodes_are_found_from_streams_without_a_node_set(fake, store):
    fake.delete(f"{NS}nodes")
    fake.delete(f"{NS}node:{NODE}")
    [node] = store.nodes()
    assert node.me_id == NODE
    assert node.attributes == []


def test_disconnected_nodes_come_last_without_a_status(fake, store):
    fake.strings[f"{NS}stream:gnb_001_001_0001"] = json.dumps({"head": -1})
    fake.sets[f"{NS}ues:gnb_001_001_0002"] = {"x"}
    assert [(n.me_id, n.status) for n in store.nodes()] == [
        (NODE, "active"),
        ("gnb_001_001_0001", None),
        ("gnb_001_001_0002", None),
    ]


def test_ue_events(fake, store):
    ue = "6b203fc500000001"
    assert [e.idx for e in store.ue_events(NODE, ue, 3)] == [4, 5, 6]
    fake.delete(f"{NS}{event_key(NODE, 5)}")
    assert [e.idx for e in store.ue_events(NODE, ue, 3)] == [4, 6]
    assert store.ue_events(NODE, "nope", 3) == []


def test_stream(store):
    stream = store.stream(NODE)
    assert (stream.head, stream.low, stream.dropped, stream.lost) == (54, 0, 0, 0)
    assert store.stream("gnb_missing") is None


def test_events_in_order_with_layers(store):
    events = store.events(NODE, 0, 54)
    assert [e.idx for e in events] == list(range(55))
    first = events[0]
    assert first.ue is None and first.layers[0].msg == "F1Setup"
    rrc = next(layer for e in events for layer in e.layers if layer.proto == "NR-RRC")
    assert rrc.channel  # "class" in SDL
    ciphered = [layer for e in events for layer in e.layers if layer.opaque == "ciphered"]
    assert ciphered and all(layer.msg is None for layer in ciphered)


def test_deleted_and_unreadable_events_are_skipped(fake, store):
    fake.delete(f"{NS}{event_key(NODE, 3)}")
    fake.strings[f"{NS}{event_key(NODE, 4)}"] = "not json"
    fake.strings[f"{NS}{event_key(NODE, 5)}"] = json.dumps({"idx": 5})
    assert [e.idx for e in store.events(NODE, 2, 6)] == [2, 6]
    assert store.events(NODE, 6, 5) == []


def test_ue_contexts(store):
    ues = store.ue_contexts(NODE)
    assert [u.gnb_du_ue_f1ap_id for u in ues] == [25359, 35835]
    assert ues[0].released_t_us is not None and ues[1].released_t_us is None


def test_event_keys_have_ten_digits():
    assert event_key("n", 7) == "ev:n:0000000007"


# ------------------------------------------------------------ derived data


def event(dir, src, dst, **attrs):
    return CpEvent(
        idx=0,
        epoch=1,
        seq=0,
        t_us=1,
        dir=dir,
        layers=[{"proto": "F1AP", "attrs": {"ip.src": src, "ip.dst": dst, **attrs}}],
    )


def test_du_and_cu_follow_the_direction():
    up, down = event("UL", "10.0.0.1", "10.0.0.9"), event("DL", "10.0.0.9", "10.0.0.1")
    assert (up.du_ip, up.cu_ip) == (down.du_ip, down.cu_ip) == ("10.0.0.1", "10.0.0.9")
    assert up.bs_id == down.bs_id == "10.0.0.1-10.0.0.9"


def test_events_without_ips_have_no_base_station():
    e = CpEvent(idx=0, epoch=1, seq=0, t_us=1, dir="UL", layers=[{"proto": "F1AP"}])
    assert e.bs_id is None and e.du_ue_id is None
    assert base_stations([e]) == []


def test_base_stations_take_names_and_du_id_from_f1_setup(store):
    [bs] = base_stations(store.events(NODE, 0, 54))
    assert (bs.du_ip, bs.cu_ip, bs.gnb_du_id) == ("127.0.0.1", "127.0.0.4", 3584)
    assert (bs.du_name, bs.cu_name) == ("gNB-DU-OAI", "gNB-CU-OAI")
    assert bs.n_events == 55


def test_two_cu_du_pairs_are_two_base_stations():
    stations = base_stations(
        [
            event("UL", "10.0.0.1", "10.0.0.9", **{"f1ap.gnb_du_id": 1}),
            event("UL", "10.0.0.2", "10.0.0.9", **{"f1ap.gnb_du_id": 2}),
            event("DL", "10.0.0.9", "10.0.0.2"),
        ]
    )
    assert [(b.id, b.gnb_du_id, b.n_events) for b in stations] == [
        ("10.0.0.1-10.0.0.9", 1, 1),
        ("10.0.0.2-10.0.0.9", 2, 2),
    ]


def test_du_ue_id_comes_from_f1ap():
    e = event("UL", "a", "b", **{"f1ap.gnb_du_ue_f1ap_id": 25359})
    assert e.du_ue_id == 25359


# ----------------------------------------------------------------- paging


def test_first_page_is_the_newest_events(bridge):
    page = bridge.cp_events(NODE, limit=10)
    assert [e.idx for e in page.events] == list(range(45, 55))
    assert (page.head, page.low, page.more, page.missed, page.reset) == (54, 0, False, 0, False)


def test_later_pages_continue_after_the_last_index(bridge):
    page = bridge.cp_events(NODE, after=40, limit=10)
    assert [e.idx for e in page.events] == list(range(41, 51))
    assert page.more
    page = bridge.cp_events(NODE, after=50, limit=10)
    assert [e.idx for e in page.events] == [51, 52, 53, 54] and not page.more
    assert bridge.cp_events(NODE, after=54).events == []


def test_events_deleted_before_they_were_read_are_counted(fake, bridge):
    fake.set_stream(low=20)
    page = bridge.cp_events(NODE, after=9, limit=5)
    assert page.missed == 10
    assert [e.idx for e in page.events] == [20, 21, 22, 23, 24]


def test_a_cleared_stream_starts_over(bridge):
    page = bridge.cp_events(NODE, after=300, limit=5)
    assert page.reset and [e.idx for e in page.events] == [50, 51, 52, 53, 54]


def test_page_size_is_capped(fake, bridge):
    assert len(bridge.cp_events(NODE, limit=0).events) == 1
    fake.set_stream(head=5000)  # most of these do not exist; only the range matters
    page = bridge.cp_events(NODE, after=0, limit=10_000)
    assert page.more  # 2000 at most per page


def test_unknown_node(bridge):
    with pytest.raises(LookupError, match="gnb_missing"):
        bridge.cp_events("gnb_missing")


def test_overview(bridge):
    [overview] = bridge.cp_overview()
    assert overview.node.me_id == NODE
    assert overview.stream.head == 54
    assert len(overview.ues) == 2


# ------------------------------------------------------------ RAN overview


def test_ran_overview(bridge):
    [bs] = bridge.ran_overview()
    assert (bs.id, bs.active, bs.subscription_status) == (NODE, True, "active")
    assert (bs.mcc, bs.mnc, bs.cell_ids) == ("208", "99", [12345678])
    assert bs.last_event_ms == 1797275640296
    assert [(u.du_ue_id, u.state.value) for u in bs.ues] == [
        (25359, "released"),
        (35835, "connected"),
    ]
    assert bs.ues[0].identity.model_dump() == {"type": "SUCI", "value": "2089900004778"}
    assert bs.ues[0].last_update_ms == 1797275640291
    assert bs.connected_du_ue_ids() == {35835}


def test_a_removed_node_record_makes_the_base_station_inactive(fake, bridge):
    fake.delete(f"{NS}nodes")
    fake.delete(f"{NS}node:{NODE}")
    [bs] = bridge.ran_overview()
    assert not bs.active and bs.subscription_status is None
    assert [u.state.value for u in bs.ues] == ["released", "unknown"]


@pytest.mark.parametrize("removed", [False, True])
def test_the_cell_is_known_without_ues(fake, bridge, removed):
    fake.delete(f"{NS}ues:{NODE}")
    if removed:
        fake.delete(f"{NS}nodes")
        fake.delete(f"{NS}node:{NODE}")
    [bs] = bridge.ran_overview()
    assert (bs.mcc, bs.mnc, bs.cell_ids, bs.ues) == ("208", "99", [12345678], [])


def test_a_failed_subscription_is_not_active(fake, bridge):
    key = f"{NS}node:{NODE}"
    fake.strings[key] = fake.strings[key].replace('"status": "active"', '"status": "failed"')
    [bs] = bridge.ran_overview()
    assert not bs.active and bs.subscription_status == "failed"


def test_identities_are_looked_up_once(fake, bridge):
    bridge.ran_overview()
    first, fake.calls = fake.calls, 0
    [bs] = bridge.ran_overview()
    assert fake.calls == first - 4  # a set and an MGET less for each of the two UEs
    assert bs.ues[1].identity.value == "2089900004778"


def test_an_identity_without_a_value_keeps_its_type():
    e = event("UL", "a", "b", **{"nas.mobile_identity_type": 2})
    assert identity_from_events([e]).model_dump() == {"type": "5G-GUTI", "value": None}
    assert identity_from_events([]) is None


def test_ran_overview_in_simulation_uses_the_sample_network():
    bridge = Bridge.from_config(BridgeConfig())
    network = bridge.network()
    view = bridge.ran_overview()
    assert [b.id for b in view] == [str(c) for c in network.cells]
    active = {(c, ue) for b in view for c in b.cell_ids for ue in b.connected_du_ue_ids()}
    assert active == network.active_ue_keys()


def test_simulation_mode_has_no_control_plane():
    bridge = Bridge.from_config(BridgeConfig())
    with pytest.raises(NotConfiguredError, match="simulation"):
        bridge.cp_overview()


def test_osc_profile_has_a_control_plane():
    bridge = Bridge.from_config(BridgeConfig(telemetry="osc", xapps="osc"))
    assert isinstance(bridge.control_plane, OscControlPlaneStore)


# ------------------------------------------------------------ SDL address


class FakeEndpoints:
    def __init__(self, subsets=None, error=None):
        self.subsets, self.error, self.asked = subsets, error, []

    def read_namespaced_endpoints(self, name, namespace, _request_timeout=None):
        self.asked.append((namespace, name))
        if self.error:
            raise self.error
        return SimpleNamespace(subsets=self.subsets)


def subset(ips, port=6379):
    return SimpleNamespace(
        addresses=[SimpleNamespace(ip=ip) for ip in ips], ports=[SimpleNamespace(port=port)]
    )


def test_configured_address_wins():
    settings = OscSettings(sdl_host="10.1.2.3", sdl_port=6380)
    assert sdl_address(settings, env={}, api=FakeEndpoints(error=AssertionError)) == (
        "10.1.2.3",
        6380,
    )


def test_inside_the_cluster_the_service_name_is_used():
    env = {"KUBERNETES_SERVICE_HOST": "10.96.0.1"}
    assert sdl_address(OscSettings(), env=env) == ("service-ricplt-dbaas-tcp.ricplt", 6379)


def test_outside_the_cluster_the_pod_is_found_through_the_api():
    api = FakeEndpoints([subset([]), subset(["10.244.0.3"], 6379)])
    assert sdl_address(OscSettings(), env={}, api=api) == ("10.244.0.3", 6379)
    assert api.asked == [("ricplt", "service-ricplt-dbaas-tcp")]


def test_no_ready_sdl_pod():
    with pytest.raises(SdlError, match="no ready pod.*MOBIBRIDGE_SDL_HOST"):
        sdl_address(OscSettings(), env={}, api=FakeEndpoints([]))


def test_api_errors_say_what_failed():
    api = FakeEndpoints(error=ConnectionRefusedError("refused"))
    with pytest.raises(KubeError, match="looking up the SDL service"):
        sdl_address(OscSettings(), env={}, api=api)


def test_sdl_host_from_env():
    osc = BridgeConfig.from_env({"MOBIBRIDGE_SDL_HOST": "10.1.2.3:6380"}).osc
    assert (osc.sdl_host, osc.sdl_port) == ("10.1.2.3", 6380)
    osc = BridgeConfig.from_env({"MOBIBRIDGE_SDL_HOST": "dbaas.local"}).osc
    assert (osc.sdl_host, osc.sdl_port) == ("dbaas.local", 6379)


# ----------------------------------------------------------------- errors


def test_unreachable_sdl_is_reported_and_reconnects(monkeypatch):
    clients = []

    class Down:
        def get(self, key):
            raise redis.ConnectionError("Connection refused")

    def make(**kwargs):
        clients.append(kwargs)
        return Down()

    monkeypatch.setattr(redis, "Redis", make)
    store = OscControlPlaneStore(OscSettings(sdl_host="10.9.9.9"))
    for _ in range(2):
        with pytest.raises(SdlError, match=r"could not reach SDL at 10\.9\.9\.9:6379"):
            store.stream(NODE)
    assert len(clients) == 2  # the address is looked up again after a failure
    assert clients[0]["decode_responses"] is True


def test_a_stream_that_is_not_json_is_an_error(fake, store):
    fake.strings[f"{NS}stream:{NODE}"] = "garbage"
    with pytest.raises(SdlError, match="not JSON"):
        store.stream(NODE)


def test_keys_carry_the_namespace():
    reader = SdlReader(OscSettings(cp_namespace="X"), "X", client=FakeRedis({}))
    assert reader.key("nodes") == "{X},nodes"
