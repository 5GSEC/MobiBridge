from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field


def args_digest(operation: str, args: dict[str, Any]) -> str:
    payload = json.dumps({"op": operation, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


class ApprovalRequest(BaseModel):
    id: str
    operation: str
    args: dict[str, Any]
    args_digest: str
    summary: str = Field(description="What will happen, for the person approving it")
    requested_by: str
    created_at: float
    expires_at: float
    status: Literal["pending", "approved", "denied", "used", "expired"] = "pending"
    decided_by: str | None = None


class ApprovalRequired(Exception):
    """The operation needs a human approval; `request.id` identifies it."""

    def __init__(self, request: ApprovalRequest):
        super().__init__(f"{request.operation} needs approval (request {request.id})")
        self.request = request


class ApprovalError(PermissionError):
    """An approval is missing, expired, already used, or for a different action."""


class ApprovalStore:
    """In-memory approvals. One approval allows exactly one call with the same arguments."""

    def __init__(self, ttl_s: float = 900, clock: Callable[[], float] = time.time):
        self.ttl_s = ttl_s
        self.clock = clock
        self._requests: dict[str, ApprovalRequest] = {}
        self._lock = threading.Lock()

    def _expire(self, request: ApprovalRequest) -> ApprovalRequest:
        if request.status in ("pending", "approved") and self.clock() > request.expires_at:
            request.status = "expired"
        return request

    def request(
        self, operation: str, args: dict[str, Any], requested_by: str, summary: str
    ) -> ApprovalRequest:
        digest = args_digest(operation, args)
        with self._lock:
            for existing in self._requests.values():
                self._expire(existing)
                if (
                    existing.status == "pending"
                    and existing.args_digest == digest
                    and existing.requested_by == requested_by
                ):
                    return existing
            now = self.clock()
            req = ApprovalRequest(
                id=uuid.uuid4().hex[:12],
                operation=operation,
                args=args,
                args_digest=digest,
                summary=summary,
                requested_by=requested_by,
                created_at=now,
                expires_at=now + self.ttl_s,
            )
            self._requests[req.id] = req
            return req

    def get(self, request_id: str) -> ApprovalRequest | None:
        with self._lock:
            req = self._requests.get(request_id)
            return self._expire(req) if req else None

    def pending(self) -> list[ApprovalRequest]:
        with self._lock:
            return [r for r in self._requests.values() if self._expire(r).status == "pending"]

    def _decide(self, request_id: str, decided_by: str, status: str) -> ApprovalRequest:
        with self._lock:
            req = self._requests.get(request_id)
            if req is None:
                raise ApprovalError(f"unknown approval request {request_id}")
            if self._expire(req).status != "pending":
                raise ApprovalError(f"approval request {request_id} is {req.status}")
            if decided_by == req.requested_by:
                raise ApprovalError("a request must be decided by someone other than its requester")
            req.status = status  # type: ignore[assignment]
            req.decided_by = decided_by
            return req

    def approve(self, request_id: str, approver: str) -> ApprovalRequest:
        return self._decide(request_id, approver, "approved")

    def deny(self, request_id: str, approver: str) -> ApprovalRequest:
        return self._decide(request_id, approver, "denied")

    def consume(self, request_id: str, operation: str, args: dict[str, Any]) -> ApprovalRequest:
        """Use an approval for this exact call. Raises ApprovalError otherwise."""
        with self._lock:
            req = self._requests.get(request_id)
            if req is None:
                raise ApprovalError(f"unknown approval request {request_id}")
            if self._expire(req).status != "approved":
                raise ApprovalError(f"approval request {request_id} is {req.status}")
            if req.args_digest != args_digest(operation, args):
                raise ApprovalError(
                    f"approval request {request_id} was for a different action or arguments"
                )
            req.status = "used"
            return req
