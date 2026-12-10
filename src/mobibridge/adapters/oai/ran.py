"""OpenAirInterface gNB-CU controlled through its libconfig file.

Ported from MobiLLM's control_apis.py. The restart sequence is configurable
instead of hard-coded demo scripts, e.g. for the OAI-5G-Docker demo:

    restart_commands = [
        ["docker-compose", "down", "mobiflow-agent-1"],
        ["./kill_gnb_1_demo.sh"],
        ["./run_gnb_1_demo.sh"],
    ]

Commands run without a shell, one after another, and stop at the first failure.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ...models import ActionResult, RanHealth
from ..ranconfig import FileConfig


class OaiRanController(FileConfig):
    def __init__(
        self,
        config_path: Path,
        restart_commands: list[list[str]] | None = None,
        workdir: Path | None = None,
        timeout_s: float = 300,
        target: str = "gnb-cu",
    ):
        super().__init__(target, Path(config_path))
        self.restart_commands = restart_commands or []
        self.workdir = Path(workdir) if workdir else self.path.parent
        self.timeout_s = timeout_s

    def restart(self) -> ActionResult:
        if not self.restart_commands:
            return ActionResult(ok=False, message="No restart command is configured for the OAI CU")
        logs: list[str] = []
        for command in self.restart_commands:
            logs.append(f"$ {' '.join(command)}")
            try:
                result = subprocess.run(
                    command,
                    cwd=self.workdir,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                logs.append(str(e))
                return ActionResult(ok=False, message=f"Restart failed: {e}", logs=logs)
            logs += [line for line in (result.stdout + result.stderr).splitlines() if line]
            if result.returncode != 0:
                return ActionResult(
                    ok=False,
                    message=f"Restart failed: {command[0]} exited with {result.returncode}",
                    logs=logs,
                )
        return ActionResult(ok=True, message=f"{self.target} restarted", logs=logs)

    def health(self) -> RanHealth:
        if not self.path.exists():
            return RanHealth(target=self.target, running=None, detail=f"{self.path} not found")
        # TODO: check the CU process / container (e.g. via F1 setup or docker inspect).
        return RanHealth(target=self.target, running=None, detail="process state not monitored yet")
