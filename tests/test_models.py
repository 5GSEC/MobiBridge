import pytest

from mobibridge.models import BSFlow, Event, RecordError, UEFlow, describe_model

UE = "UE;4;v2.1;SECSM;1749482829;10000;1;2880;2880;0;2089900004778;2;2;0;2;ULInformationTransfer;Authenticationresponse;2;1;0;0;0;0"  # noqa: E501
BS = "BS;0;1749482804;v2.1;SECSM;10000;299;099;0;1000;1"


def test_parse_ue_flow():
    f = UEFlow.parse(UE)
    assert (f.msg_id, f.ue_id, f.nr_cell_id, f.timestamp) == (4, 2880, 10000, 1749482829)
    assert f.mobile_id == "2089900004778"
    assert (f.rrc_msg, f.nas_msg, f.rrc_state, f.nas_state) == (
        "ULInformationTransfer",
        "Authenticationresponse",
        2,
        1,
    )


def test_empty_nas_message_is_blank():
    f = UEFlow.parse(UE.replace("Authenticationresponse", " "))
    assert f.nas_msg == ""


def test_parse_bs_flow_keeps_codes_as_text():
    b = BSFlow.parse(BS)
    assert (b.nr_cell_id, b.mcc, b.mnc, b.connected) == (10000, "299", "099", True)


@pytest.mark.parametrize("bad", ["", "UE;1;2", BS, UE.replace("UE;", "XX;", 1)])
def test_bad_ue_records(bad):
    with pytest.raises(RecordError):
        UEFlow.parse(bad)


def test_parse_events():
    e = Event.parse_mobiexpert(
        "1;RRC Null Cipher;20000;1749482880;54649;The UE uses null cipher.;Critical"
    )
    assert (e.source, e.source_id, e.cell_id, e.ue_id, e.severity) == (
        "MobieXpert",
        1,
        20000,
        54649,
        "Critical",
    )
    w = Event.parse_mobiwatch(
        "lstm_v2;Abnormal UE Sequence;20000;54649;1749482880;[[43, 44, 45]];desc"
    )
    assert (w.source, w.ue_id, w.timestamp, w.severity) == (
        "MobiWatch_lstm_v2",
        54649,
        1749482880,
        "Warning",
    )
    assert w.flow_indexes == [43, 44, 45]
    assert Event.parse_mobiwatch("ae;x;1;2;3;47,48,49;d").flow_indexes == [47, 48, 49]


def test_describe_model_lists_fields_with_value_meanings():
    text = describe_model(UEFlow)
    assert "rrc_state (int): 0: INACTIVE, 1: RRC_IDLE" in text
    assert "nas_cipher_alg (int)" in text
