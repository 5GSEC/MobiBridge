from enum import Enum


class Risk(str, Enum):
    READ = "read"  # no side effects
    WRITE = "write"  # changes state but not the live network (e.g. build an xApp image)
    DISRUPTIVE = "disruptive"  # can interrupt service: needs human approval

    @property
    def level(self) -> int:
        return ["read", "write", "disruptive"].index(self.value)
