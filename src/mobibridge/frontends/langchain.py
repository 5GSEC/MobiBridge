"""LangChain tools for MobiLLM, generated from the operations catalog.

    tools = langchain_tools(bridge, names=["list_events", "search_techniques"])

Disruptive tools never act on the first call: they return an approval request.
Once a person approves it (e.g. in the 5GNAPP UI), the agent calls the tool again
with the same arguments plus `approval_id`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from langchain_core.tools import StructuredTool  # extra: langchain
from pydantic import Field, create_model
from pydantic_core import to_jsonable_python

from ..bridge import Bridge
from ..ops import Operation
from ..safety import ApprovalError, ApprovalRequired, Risk


def _dump(value: Any) -> str:
    return json.dumps(to_jsonable_python(value), default=str)


def make_tool(bridge: Bridge, op: Operation, actor: str) -> StructuredTool:
    schema = op.params
    description = op.description
    if op.risk is Risk.DISRUPTIVE:
        schema = create_model(
            schema.__name__,
            __base__=op.params,
            approval_id=(
                str | None,
                Field(default=None, description="ID of an approved request for this exact call"),
            ),
        )
        description += (
            "\n\nRequires human approval: the first call returns an approval_id. "
            "After a person approves it, call again with the same arguments and approval_id."
        )

    def call(**kwargs: Any) -> str:
        approval_id = kwargs.pop("approval_id", None)
        try:
            return _dump(bridge.run(op.name, kwargs, actor=actor, approval_id=approval_id))
        except ApprovalRequired as e:
            return _dump(
                {
                    "status": "approval_required",
                    "approval_id": e.request.id,
                    "summary": e.request.summary,
                }
            )
        except (ApprovalError, LookupError, ValueError, RuntimeError) as e:
            # Report failures to the agent instead of crashing the graph.
            return _dump({"status": "error", "error": f"{type(e).__name__}: {e}"})

    return StructuredTool.from_function(
        func=call, name=op.name, description=description, args_schema=schema
    )


def langchain_tools(
    bridge: Bridge,
    *,
    actor: str = "mobillm",
    names: Iterable[str] | None = None,
    max_risk: Risk = Risk.DISRUPTIVE,
) -> list[StructuredTool]:
    """Tools for the given operations (default: all up to `max_risk`)."""
    ops = bridge.operations(max_risk)
    if names is not None:
        wanted = set(names)
        unknown = wanted - {op.name for op in ops}
        if unknown:
            raise KeyError(f"unknown or not allowed operations: {sorted(unknown)}")
        ops = [op for op in ops if op.name in wanted]
    return [make_tool(bridge, op, actor) for op in ops]
