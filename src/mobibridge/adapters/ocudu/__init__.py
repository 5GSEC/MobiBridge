"""OCUDU CU/DU adapter. Planned.

To decide first: how OCUDU exposes configuration (config file + restart, or a
remote management interface) and which parameters may be tuned. The 5GSEC
`ocudu-config` repository may provide the config handling. The adapter must
implement `mobibridge.ports.RanController`; `ConfigHistory` in
`mobibridge.adapters.ranconfig` gives versioning and rollback for text configs.
"""

from __future__ import annotations

from ...models import ActionResult, ConfigCheck, RanConfig, RanHealth

PLANNED = "the OCUDU adapter is not implemented yet"


class OcuduRanController:
    target = "ocudu-cu"

    def get_config(self) -> RanConfig:
        raise NotImplementedError(PLANNED)

    def check_config(self, text: str) -> ConfigCheck:
        raise NotImplementedError(PLANNED)

    def apply_config(self, text: str, expected_version: str) -> RanConfig:
        raise NotImplementedError(PLANNED)

    def rollback(self) -> RanConfig:
        raise NotImplementedError(PLANNED)

    def restart(self) -> ActionResult:
        raise NotImplementedError(PLANNED)

    def health(self) -> RanHealth:
        raise NotImplementedError(PLANNED)
