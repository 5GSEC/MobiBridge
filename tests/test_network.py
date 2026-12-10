from mobibridge.models import BSFlow, Event, UEFlow, build_network


def ue(msg_id, cell, ue_id, ts, rnti=1):
    return UEFlow.parse(
        f"UE;{msg_id};v2.1;SECSM;{ts};{cell};1;{ue_id};{rnti};0;001;2;2;0;2;RRCSetup; ;2;0;0;0;0;0"
    )


def bs(msg_id, cell, ts, status=1):
    return BSFlow.parse(f"BS;{msg_id};{ts};v2.1;SECSM;{cell};001;01;1;1000;{status}")


def test_ues_grouped_by_cell_with_latest_metadata():
    net = build_network([bs(0, 1, 100)], [ue(1, 1, 7, 100, rnti=5), ue(2, 1, 7, 105, rnti=9)])
    u = net.cells[1].ues[7]
    assert (u.rnti, u.first_seen, u.last_seen, len(u.flows)) == (9, 100, 105, 2)


def test_records_older_than_the_cell_are_dropped():
    # The cell reconnected at t=200; a UE last seen at t=150 is gone.
    net = build_network([bs(0, 1, 100), bs(1, 1, 200)], [ue(1, 1, 7, 150), ue(2, 1, 8, 210)])
    assert list(net.cells[1].ues) == [8]


def test_numeric_timestamp_comparison():
    # The old code compared timestamps as strings ("99" > "100").
    net = build_network([bs(0, 1, 99)], [ue(1, 1, 7, 100)])
    assert 7 in net.cells[1].ues


def test_ue_ids_repeat_across_cells():
    net = build_network([bs(0, 1, 0), bs(1, 2, 0, status=2)], [ue(1, 1, 7, 1), ue(2, 2, 7, 1)])
    assert net.active_ue_keys() == {(1, 7)}  # cell 2 is disconnected


def test_event_activity(bridge):
    events = bridge.events()
    assert events and all(isinstance(e, Event) for e in events)
    assert all(e.active for e in events)  # every sample event's UE is attached

    net = bridge.network()
    del net.cells[20000].ues[54649]
    by_ue = {(e.ue_id, e.active) for e in bridge.events(net)}
    assert (54649, False) in by_ue and (60544, True) in by_ue


def test_matches_sample_network(bridge):
    net = bridge.network()
    assert {c: sorted(x.ues) for c, x in net.cells.items()} == {
        10000: [2880, 53243, 57035, 61923],
        20000: [54649, 60544],
        30000: [11818, 38835, 39592],
    }
