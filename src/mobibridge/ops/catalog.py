from __future__ import annotations

import inspect
import json
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, create_model

from ..safety import Risk


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    risk: Risk
    params: type[BaseModel]
    fn: Callable[..., Any]
    resource: str | None = None  # calls on the same resource never run concurrently

    def summary(self, args: dict[str, Any], limit: int = 300) -> str:
        text = json.dumps(args, default=str)
        if len(text) > limit:
            text = text[:limit] + "…"
        return f"{self.name} {text}"


REGISTRY: dict[str, Operation] = {}


def operation(risk: Risk = Risk.READ, resource: str | None = None):
    """Register `fn(bridge, **params)` as an operation.

    Parameters come from the signature (use `Annotated[T, Field(description=...)]`
    to document them); the docstring is the description callers and LLMs see.
    """

    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        # `Bridge` is only imported for type checking in operation modules.
        hints = typing.get_type_hints(fn, localns={"Bridge": Any}, include_extras=True)
        params = list(inspect.signature(fn).parameters.values())[1:]  # skip `bridge`
        fields = {
            p.name: (hints[p.name], ... if p.default is inspect.Parameter.empty else p.default)
            for p in params
        }
        model = create_model(  # type: ignore[call-overload]
            "".join(part.title() for part in fn.__name__.split("_")) + "Params",
            __config__=ConfigDict(extra="forbid"),
            **fields,
        )
        REGISTRY[fn.__name__] = Operation(
            name=fn.__name__,
            description=inspect.cleandoc(fn.__doc__ or fn.__name__),
            risk=risk,
            params=model,
            fn=fn,
            resource=resource,
        )
        return fn

    return register
