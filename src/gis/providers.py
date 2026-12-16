"""Explicit title providers. Unsupported jurisdictions never inherit another state's rules."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from ingestion.gis_client import query
from schemas import Tenement
from schemas.entities import State

from .layers import tenement


class TitleProvider(Protocol):
    @property
    def layer(self) -> Literal["wa", "sa"]: ...
    def request(self, titles: list[str]) -> dict[str, str]: ...
    def normalize(self, row: dict[str, Any], source_version: str) -> Tenement: ...


@dataclass(frozen=True)
class StateProvider:
    jurisdiction: State
    layer: Literal["wa", "sa"]

    def request(self, titles: list[str]) -> dict[str, str]:
        return query(self.layer, titles=titles)

    def normalize(self, row: dict[str, Any], source_version: str) -> Tenement:
        return tenement(self.jurisdiction, row, source_version)


PROVIDERS: dict[str, TitleProvider] = {
    "WA": StateProvider("WA", "wa"),
    "SA": StateProvider("SA", "sa"),
}


def provider(state: str) -> TitleProvider:
    if state not in PROVIDERS:
        raise ValueError(f"Unsupported jurisdiction {state}")
    return PROVIDERS[state]
