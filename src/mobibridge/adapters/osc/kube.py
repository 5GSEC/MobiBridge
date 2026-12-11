"""Kubernetes API access: finding credentials and turning client errors into clear ones."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ...config import OscSettings
from ...ports import NotConfiguredError

log = logging.getLogger(__name__)


class KubeError(RuntimeError):
    """The Kubernetes API could not be reached or refused the request."""


def kubeconfig_path(settings: OscSettings, env: Mapping[str, str] | None = None) -> Path | None:
    """The kubeconfig file to use, or None to use the pod's service account.

    1. `settings.kubeconfig` (MOBIBRIDGE_KUBECONFIG), which must be readable.
    2. In-cluster credentials, when running inside a Kubernetes pod.
    3. The first readable file of $KUBECONFIG, then ~/.kube/config.

    Unreadable files are skipped with a warning instead of failing. A common case:
    a system-wide KUBECONFIG pointing at /root/.kube/config, which other users
    cannot read, while their own ~/.kube/config works.
    """
    env = os.environ if env is None else env
    if settings.kubeconfig is not None:
        path = Path(settings.kubeconfig).expanduser()
        if not os.access(path, os.R_OK):
            raise KubeError(f"kubeconfig {path} does not exist or is not readable")
        return path
    if env.get("KUBERNETES_SERVICE_HOST"):
        return None

    named = [Path(p) for p in env.get("KUBECONFIG", "").split(os.pathsep) if p]
    candidates = [*named, Path(env.get("HOME", "~"), ".kube", "config").expanduser()]
    for path in candidates:
        # os.access never raises; Path.exists() does when a parent such as /root
        # cannot be entered.
        if os.access(path, os.R_OK):
            return path
        if path in named:
            log.warning("skipping KUBECONFIG entry %s: missing or not readable", path)
    tried = ", ".join(str(p) for p in candidates)
    raise KubeError(
        f"no readable kubeconfig (tried {tried}); set MOBIBRIDGE_KUBECONFIG to a file this "
        "user can read"
    )


def core_api(settings: OscSettings) -> Any:
    """A CoreV1Api client. Does not change the kubernetes package's global config."""
    try:
        from kubernetes import client, config
    except ImportError as e:
        raise NotConfiguredError(
            "the osc profile needs the kubernetes package: pip install 'mobibridge[osc]'"
        ) from e

    path = kubeconfig_path(settings)
    if path is None:
        configuration = client.Configuration()
        config.load_incluster_config(client_configuration=configuration)
        return client.CoreV1Api(client.ApiClient(configuration))
    try:
        return client.CoreV1Api(config.new_client_from_config(config_file=str(path)))
    except config.ConfigException as e:
        raise KubeError(f"invalid kubeconfig {path}: {e}") from e


def describe_error(e: Exception, action: str) -> KubeError:
    """A KubeError that says what failed, for API errors and connection errors."""
    status = getattr(e, "status", None)
    if status:  # kubernetes.client.ApiException
        hint = {
            401: " (the kubeconfig's credentials were rejected)",
            403: " (the kubeconfig's user lacks permission; it needs get/list on pods)",
        }.get(status, "")
        return KubeError(f"Kubernetes API refused {action}: {status} {e.reason}{hint}")
    return KubeError(f"could not reach the Kubernetes API while {action}: {e}")
