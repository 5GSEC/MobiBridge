"""Safety rails for operations that change the network.

Every operation has a risk tier. Reads run freely; writes are audited;
disruptive operations (deploy/undeploy, RAN config changes, restarts) also
need a human approval bound to the exact operation and arguments. This is
enforced here, so it holds no matter which agent or prompt calls the bridge.
"""

from .approvals import ApprovalError, ApprovalRequest, ApprovalRequired, ApprovalStore
from .audit import AuditLog, AuditRecord
from .risk import Risk

__all__ = [
    "ApprovalError",
    "ApprovalRequest",
    "ApprovalRequired",
    "ApprovalStore",
    "AuditLog",
    "AuditRecord",
    "Risk",
]
