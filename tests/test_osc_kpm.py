"""E2SM-KPM measurements from SDL, against a fake Redis loaded with a snapshot of
a real cluster's `{E2SM-KPM}` namespace (tests/fixtures/e2sm_kpm.json): one node,
four counters, 40 records 2 s apart, a 10 s reporting period."""

import fnmatch
import json
from pathlib import Path

import pytest

pytest.importorskip("redis")

from mobibridge import Bridge, BridgeConfig, NotConfiguredError  # noqa: E402
from mobibridge.adapters.osc import OscKpmStore  # noqa: E402
from mobibridge.adapters.sim import SimTelemetryStore, SimXAppManager  # noqa: E402
from mobibridge.bridge import KPM_MAX_POINTS  # noqa: E402
from mobibridge.config import OscSettings  # noqa: E402
from mobibridge.models import KpmNode  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "e2sm_kpm.json"
NODE = "gnb_208_099_00bc614e"
NS = "{E2SM-KPM},"
FIRST, NEWEST, STEP = 1797275592000, 1797275670000, 2000
MEASUREMENTS = [
    "RRC.ConnEstabAtt",
    "RRC.ConnEstabSucc",
    "UECNTX.ConnEstabAtt",
    "UECNTX.ConnEstabSucc",
]


class FakeRedis:
    def __init__(self):
        raw = json.loads(FIXTURE.read_text())
        self.strings = {k: json.dumps(v["string"]) for k, v in raw.items() if "string" in v}
        self.sets = {k: set(v["set"]) for k, v in raw.items() if "set" in v}
        self.mget_keys = 0

    def get(self, key):
        return self.strings.get(key)

    def mget(self, keys):
        self.mget_keys += len(keys)
        return [self.strings.get(k) for k in keys]

    def smembers(self, key):
        return set(self.sets.get(key, set()))

    def scan_iter(self, match, count=None):
        return [k for k in [*self.strings, *self.sets] if fnmatch.fnmatchcase(k, match)]

    def add_record(self, start_ms, **values):
        self.sets[f"{NS}recs:{NODE}"].add(str(start_ms))
        self.strings[f"{NS}rec:{NODE}:{start_ms}"] = json.dumps(
            {"start_ms": start_ms, "granularity_ms": STEP, "values": values}
        )


@pytest.fixture
def fake():
    return FakeRedis()


@pytest.fixture
def store(fake):
    return OscKpmStore(OscSettings(), client=fake)


@pytest.fixture
def bridge(store):
    return Bridge(telemetry=SimTelemetryStore(), xapps=SimXAppManager(), kpm=store)


# ----------------------------------------------------------------- reading


def test_nodes_come_with_their_subscription(store):
    [node] = store.nodes()
    assert node.me_id == NODE
    assert node.measurements == MEASUREMENTS
    assert (node.granularity_ms, node.reporting_period_ms) == (2000, 10000)
    assert node.status == "active"
    assert node.subscription_id
    assert node.plmn_id == "020899"


def test_nodes_fall_back_to_record_indexes(fake, store):
    del fake.sets[f"{NS}nodes"]
    assert [n.me_id for n in store.nodes()] == [NODE]


def test_record_times_are_sorted_numbers(fake, store):
    fake.sets[f"{NS}recs:{NODE}"].add("not-a-time")
    times = store.record_times(NODE)
    assert len(times) == 40
    assert times[0] == FIRST and times[-1] == NEWEST
    assert times == sorted(times)


def test_records_skip_deleted_ones(fake, store):
    del fake.strings[f"{NS}rec:{NODE}:{FIRST}"]
    records = store.records(NODE, [FIRST + STEP, FIRST])
    assert [r.start_ms for r in records] == [FIRST + STEP]
    assert set(records[0].values) == set(MEASUREMENTS)


def test_latest(store):
    assert store.latest(NODE).start_ms == NEWEST
    assert store.latest("nope") is None


def test_from_sdl_without_ran_functions():
    node = KpmNode.from_sdl("x", None)
    assert node.me_id == "x" and node.measurements == [] and node.granularity_ms is None


# ------------------------------------------------------------------ bridge


def test_overview(bridge):
    [entry] = bridge.kpm_overview()
    assert entry.node.me_id == NODE
    assert entry.latest.start_ms == NEWEST


def test_inactive_nodes_stay_listed_after_active_ones(fake, bridge):
    fake.sets[f"{NS}nodes"] = {"gnb_999_099_0001"}
    fake.strings[f"{NS}node:gnb_999_099_0001"] = fake.strings.pop(f"{NS}node:{NODE}").replace(
        NODE, "gnb_999_099_0001"
    )
    active, inactive = bridge.kpm_overview()
    assert (active.node.me_id, active.node.status) == ("gnb_999_099_0001", "active")
    assert (inactive.node.me_id, inactive.node.status) == (NODE, None)
    assert inactive.node.granularity_ms == STEP
    assert inactive.node.measurements == MEASUREMENTS
    assert len(bridge.kpm_series(NODE).records) == 40


def test_a_poll_of_an_inactive_node_still_lists_its_measurements(fake, bridge):
    del fake.strings[f"{NS}node:{NODE}"]
    series = bridge.kpm_series(NODE, after_ms=NEWEST)
    assert series.records == []
    assert series.measurements == MEASUREMENTS


def test_default_window_is_ten_reporting_periods(bridge):
    series = bridge.kpm_series(NODE)
    assert series.window_ms == 100_000
    assert series.granularity_ms == STEP and series.reporting_period_ms == 10_000
    assert series.newest_ms == NEWEST
    assert series.measurements == MEASUREMENTS
    # the window ends at the newest record, however old it is; all 78 s of data fit
    assert len(series.records) == 40
    assert series.records[0].start_ms == FIRST and series.records[-1].start_ms == NEWEST
    assert not series.reset


def test_window_keeps_records_that_start_inside_it(bridge):
    series = bridge.kpm_series(NODE, window_ms=10_000)
    assert [r.start_ms for r in series.records] == [NEWEST - 8000 + i * STEP for i in range(5)]


def test_window_is_clamped(bridge):
    assert bridge.kpm_series(NODE, window_ms=1).window_ms == STEP
    assert bridge.kpm_series(NODE, window_ms=10**12).window_ms == STEP * KPM_MAX_POINTS


def test_after_returns_only_newer_records(fake, bridge):
    assert bridge.kpm_series(NODE, after_ms=NEWEST).records == []
    fake.add_record(NEWEST + STEP, **{"RRC.ConnEstabAtt": 3})
    series = bridge.kpm_series(NODE, after_ms=NEWEST)
    assert [r.start_ms for r in series.records] == [NEWEST + STEP]
    assert series.records[0].values == {"RRC.ConnEstabAtt": 3}


def test_after_only_reads_what_it_returns(fake, bridge):
    bridge.kpm_series(NODE, after_ms=NEWEST - 2 * STEP)
    assert fake.mget_keys == 2


def test_after_past_newest_is_a_reset(bridge):
    series = bridge.kpm_series(NODE, after_ms=NEWEST + 60_000)
    assert series.reset
    assert len(series.records) == 40


def test_new_measurements_are_listed(fake, bridge):
    fake.add_record(NEWEST + STEP, **{"DRB.UEThpDl": 1.5})
    assert bridge.kpm_series(NODE).measurements == [*MEASUREMENTS, "DRB.UEThpDl"]


def test_node_without_info_uses_the_record_spacing(fake, bridge):
    del fake.strings[f"{NS}node:{NODE}"]
    series = bridge.kpm_series(NODE)
    assert series.granularity_ms == STEP
    assert series.window_ms == 10 * 5 * STEP
    assert series.measurements == MEASUREMENTS


def test_unknown_node(bridge):
    with pytest.raises(LookupError):
        bridge.kpm_series("nope")


def test_not_available_in_simulation():
    bridge = Bridge.from_config(BridgeConfig())
    with pytest.raises(NotConfiguredError, match="simulation"):
        bridge.kpm_overview()


def test_osc_profile_builds_the_store():
    bridge = Bridge.from_config(BridgeConfig(telemetry="osc", xapps="sim"))
    assert isinstance(bridge.kpm, OscKpmStore)
