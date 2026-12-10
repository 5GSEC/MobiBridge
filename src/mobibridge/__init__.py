"""MobiBridge: the bridge between 5GSEC applications and O-RAN environments.

from mobibridge import Bridge
bridge = Bridge.from_config()            # profile from MOBIBRIDGE_* env vars
bridge.run("list_events", {"active_only": True}, actor="dashboard")
"""

from .bridge import Bridge
from .config import BridgeConfig
from .ports import ConflictError, NotConfiguredError
from .safety import ApprovalError, ApprovalRequired, Risk

__version__ = "0.1.0"

__all__ = [
    "ApprovalError",
    "ApprovalRequired",
    "Bridge",
    "BridgeConfig",
    "ConflictError",
    "NotConfiguredError",
    "Risk",
    "__version__",
]
