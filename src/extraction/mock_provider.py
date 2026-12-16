"""Fixed, locally supplied responses. No client imports or environment lookup."""

from pathlib import Path
from typing import Literal

Stage = Literal["route", "extract", "escalate"]


def replay(directory: Path, stage: Stage) -> str:
    if stage not in ("route", "extract", "escalate"):
        raise ValueError("Unknown stage")
    return (directory / f"{stage}.json").read_text(encoding="utf-8")
