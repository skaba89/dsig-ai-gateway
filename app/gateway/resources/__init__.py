"""Read-only admission signals from the Ollama engine's cgroup v2."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024


@dataclass(frozen=True)
class EngineMemory:
    limit_mib: int | None
    available_mib: int | None


@dataclass(frozen=True)
class EngineMemoryProbe:
    root: Path
    relative_group: Path

    def __post_init__(self) -> None:
        parts = self.relative_group.parts
        if self.relative_group.anchor or ".." in parts or not parts:
            raise ValueError("OLLAMA_CGROUP_GROUP must identify a child of OLLAMA_CGROUP_ROOT")

    def __call__(self) -> EngineMemory | None:
        """None means unavailable. Two null limits mean a readable, unlimited hierarchy."""
        try:
            root = self.root.resolve(strict=True)
            group = (root / self.relative_group).resolve(strict=True)
            if root not in group.parents:
                return None
            limits: list[int] = []
            available: list[int] = []
            for scope in (group, *group.parents):
                try:
                    maximum = (scope / "memory.max").read_text(encoding="ascii").strip()
                except FileNotFoundError:
                    # The true cgroup v2 root has controllers but no per-group memory ceiling.
                    if (scope == root and (scope / "cgroup.controllers").is_file()
                            and not (scope / "cgroup.type").exists()
                            and not (scope / "memory.current").exists()):
                        break
                    raise
                if maximum != "max":
                    limit = int(maximum)
                    used = int((scope / "memory.current").read_text(encoding="ascii"))
                    if limit < 0 or used < 0:
                        return None
                    limits.append(limit)
                    available.append(max(0, limit - used))
                if scope == root:
                    break
        except (OSError, RuntimeError, ValueError):
            return None
        return EngineMemory(
            limit_mib=min(limits) // MIB if limits else None,
            available_mib=min(available) // MIB if available else None,
        )
