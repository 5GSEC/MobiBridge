"""SDL read directly from the dbaas Redis service, instead of `kubectl exec ... sdlcli`.

SDL stores a key of namespace `ns` as the Redis key "{ns},key". Values written by
the E2SM-CP and E2SM-KPM xApps are JSON strings; sets are Redis sets. Only read commands are
used (GET, MGET, SMEMBERS, SCAN).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Mapping
from typing import Any

from ...config import OscSettings
from ...models import CpEvent, CpNode, CpStream, KpmNode, KpmRecord, UeContext
from ...ports import NotConfiguredError
from .kube import core_api, describe_error

log = logging.getLogger(__name__)

MGET_CHUNK = 500


class SdlError(RuntimeError):
    """SDL could not be reached or returned data that could not be read."""


def sdl_address(
    settings: OscSettings, env: Mapping[str, str] | None = None, api: Any = None
) -> tuple[str, int]:
    """Where the dbaas Redis listens.

    1. `settings.sdl_host` (MOBIBRIDGE_SDL_HOST).
    2. Inside the cluster: the service's DNS name.
    3. Outside: the ready pod behind the service, from the Kubernetes API. The
       service is headless, so its name does not resolve from the host and it has
       no cluster IP; the pod IP is reachable from the cluster's nodes.
    """
    env = os.environ if env is None else env
    if settings.sdl_host:
        return settings.sdl_host, settings.sdl_port
    service, namespace = settings.sdl_service, settings.platform_namespace
    if env.get("KUBERNETES_SERVICE_HOST"):
        return f"{service}.{namespace}", settings.sdl_port

    api = api if api is not None else core_api(settings)
    try:
        endpoints = api.read_namespaced_endpoints(
            service, namespace, _request_timeout=settings.request_timeout_s
        )
    except Exception as e:
        raise describe_error(e, f"looking up the SDL service {namespace}/{service}") from e
    for subset in endpoints.subsets or []:
        ports = [p.port for p in subset.ports or [] if p.port]
        for address in subset.addresses or []:
            return address.ip, ports[0] if ports else settings.sdl_port
    raise SdlError(
        f"the SDL service {namespace}/{service} has no ready pod; set MOBIBRIDGE_SDL_HOST "
        "to reach it directly"
    )


class SdlReader:
    """Read-only access to one SDL namespace."""

    def __init__(self, settings: OscSettings, namespace: str, client: Any = None, api: Any = None):
        self.settings = settings
        self.namespace = namespace
        self._client = client
        self._api = api
        self._address: tuple[str, int] | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                import redis
            except ImportError as e:
                raise NotConfiguredError(
                    "the osc profile needs the redis package: pip install 'mobibridge[osc]'"
                ) from e
            self._address = sdl_address(self.settings, api=self._api)
            host, port = self._address
            timeout = self.settings.request_timeout_s
            self._client = redis.Redis(
                host=host,
                port=port,
                socket_timeout=timeout,
                socket_connect_timeout=timeout,
                decode_responses=True,
            )
        return self._client

    def key(self, key: str) -> str:
        return f"{{{self.namespace}}},{key}"

    def _run(self, action: str, fn):
        client = self.client
        try:
            return fn(client)
        except Exception as e:
            where = f"{self._address[0]}:{self._address[1]}" if self._address else "SDL"
            if _is_connection_error(e):
                # The pod may have moved; look the address up again next time.
                self._client = None if self._address else self._client
                raise SdlError(f"could not reach SDL at {where} while {action}: {e}") from e
            raise SdlError(f"SDL refused {action}: {e}") from e

    def get_json(self, key: str) -> Any:
        raw = self._run(f"reading {self.key(key)}", lambda c: c.get(self.key(key)))
        return None if raw is None else _decode(self.key(key), raw)

    def get_json_many(self, keys: list[str]) -> list[Any]:
        """Values in the order of `keys`; None for missing or unreadable ones."""
        out: list[Any] = []
        for i in range(0, len(keys), MGET_CHUNK):
            full = [self.key(k) for k in keys[i : i + MGET_CHUNK]]
            raws = self._run(f"reading {len(full)} keys", lambda c, full=full: c.mget(full))
            for key, raw in zip(full, raws, strict=True):
                out.append(None if raw is None else _decode(key, raw, strict=False))
        return out

    def members(self, key: str) -> set[str]:
        return set(self._run(f"reading {self.key(key)}", lambda c: c.smembers(self.key(key))))

    def scan(self, pattern: str) -> list[str]:
        """Keys (without the namespace prefix) matching a pattern."""
        prefix = self.key("")
        keys = self._run(
            f"listing {prefix}{pattern}",
            lambda c: list(c.scan_iter(match=prefix + pattern, count=1000)),
        )
        return [k[len(prefix) :] for k in keys]


class OscControlPlaneStore:
    """E2SM-CP telemetry from the SDL namespace written by the MobiFlow xApp."""

    def __init__(self, settings: OscSettings, client: Any = None, api: Any = None):
        self.sdl = SdlReader(settings, settings.cp_namespace, client=client, api=api)

    def nodes(self) -> list[CpNode]:
        # The xApp removes a node (set member and record) when it disconnects, but
        # its stream and UE contexts stay.
        names = self.sdl.members("nodes")
        for key in self.sdl.scan("[su]*:*"):  # not the events, of which there are many
            kind, _, name = key.partition(":")
            if kind in ("stream", "ues"):
                names.add(name)
        ordered = sorted(names)
        raws = self.sdl.get_json_many([f"node:{n}" for n in ordered])
        nodes = [CpNode.from_sdl(n, raw) for n, raw in zip(ordered, raws, strict=True)]
        return sorted(nodes, key=lambda n: n.status is None)

    def stream(self, me_id: str) -> CpStream | None:
        raw = self.sdl.get_json(f"stream:{me_id}")
        return None if raw is None else _model(CpStream, raw, f"stream:{me_id}")

    def events(self, me_id: str, first: int, last: int) -> list[CpEvent]:
        if last < first:
            return []
        keys = [event_key(me_id, i) for i in range(first, last + 1)]
        return _models(CpEvent, keys, self.sdl.get_json_many(keys))

    def ue_contexts(self, me_id: str) -> list[UeContext]:
        ids = sorted(self.sdl.members(f"ues:{me_id}"))
        keys = [f"ue:{me_id}:{i}" for i in ids]
        ues = _models(UeContext, keys, self.sdl.get_json_many(keys))
        return sorted(ues, key=lambda u: (u.first_idx is None, u.first_idx or 0, u.ran_ue_id))

    def ue_events(self, me_id: str, ran_ue_id: str, limit: int) -> list[CpEvent]:
        members = self.sdl.members(f"ue_ev:{me_id}:{ran_ue_id}")
        indexes = sorted(int(m) for m in members if m.isdigit())[:limit]
        keys = [event_key(me_id, i) for i in indexes]
        return _models(CpEvent, keys, self.sdl.get_json_many(keys))


class OscKpmStore:
    """E2SM-KPM measurements from the SDL namespace written by the KPM xApp."""

    def __init__(self, settings: OscSettings, client: Any = None, api: Any = None):
        self.sdl = SdlReader(settings, settings.kpm_namespace, client=client, api=api)

    def nodes(self) -> list[KpmNode]:
        # The xApp removes a node (set member and record) when it disconnects, but
        # its measurement records stay.
        names = self.sdl.members("nodes")
        names |= {k.removeprefix("recs:") for k in self.sdl.scan("recs:*")}
        ordered = sorted(names)
        raws = self.sdl.get_json_many([f"node:{n}" for n in ordered])
        nodes = [KpmNode.from_sdl(n, raw) for n, raw in zip(ordered, raws, strict=True)]
        return sorted(nodes, key=lambda n: n.status is None)

    def node(self, me_id: str) -> KpmNode | None:
        raw = self.sdl.get_json(f"node:{me_id}")
        return None if raw is None else KpmNode.from_sdl(me_id, raw)

    def latest(self, me_id: str) -> KpmRecord | None:
        raw = self.sdl.get_json(f"latest:{me_id}")
        return None if raw is None else _model(KpmRecord, raw, f"latest:{me_id}")

    def record_times(self, me_id: str) -> list[int]:
        members = self.sdl.members(f"recs:{me_id}")
        return sorted(int(m) for m in members if m.lstrip("-").isdigit())

    def records(self, me_id: str, times: list[int]) -> list[KpmRecord]:
        keys = [record_key(me_id, t) for t in sorted(times)]
        return _models(KpmRecord, keys, self.sdl.get_json_many(keys))


def record_key(me_id: str, start_ms: int) -> str:
    return f"rec:{me_id}:{start_ms}"


def event_key(me_id: str, index: int) -> str:
    return f"ev:{me_id}:{index:010d}"


def _decode(key: str, raw: str, strict: bool = True) -> Any:
    try:
        return json.loads(raw)
    except ValueError as e:
        if strict:
            raise SdlError(f"{key} is not JSON: {raw[:80]!r}") from e
        log.warning("skipping %s: not JSON", key)
        return None


def _model(cls, raw: Any, key: str):
    try:
        return cls.model_validate(raw)
    except ValueError as e:
        raise SdlError(f"{key} does not match the expected format: {e}") from e


def _models(cls, keys: Iterable[str], raws: Iterable[Any]) -> list:
    out = []
    for key, raw in zip(keys, raws, strict=True):
        if raw is None:  # deleted since the stream was read
            continue
        try:
            out.append(cls.model_validate(raw))
        except ValueError as e:
            log.warning("skipping %s: does not match the expected format: %s", key, e)
    return out


def _is_connection_error(e: Exception) -> bool:
    try:
        import redis
    except ImportError:
        return False
    return isinstance(e, (redis.ConnectionError, redis.TimeoutError, OSError))
