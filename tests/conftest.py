from pathlib import Path

import pytest

from mobibridge import Bridge
from mobibridge.adapters.mitre import FightKnowledge
from mobibridge.adapters.sim import SimRanController, SimTelemetryStore, SimXAppManager

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def knowledge():
    return FightKnowledge(FIXTURES / "fight_sample.json")


@pytest.fixture
def bridge(knowledge):
    return Bridge(
        telemetry=SimTelemetryStore(),
        xapps=SimXAppManager(),
        ran=SimRanController(),
        knowledge=knowledge,
    )
