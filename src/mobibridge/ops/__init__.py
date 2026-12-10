"""The operations catalog: everything callers can do through the bridge.

Each operation is defined once (a typed function plus its risk tier) and
reused by every front end: the 5GNAPP REST API, MobiLLM's LangChain tools,
and later an MCP server.
"""

from . import builtin  # noqa: F401  (registers the built-in operations)
from .catalog import REGISTRY, Operation, operation

__all__ = ["REGISTRY", "Operation", "operation"]
