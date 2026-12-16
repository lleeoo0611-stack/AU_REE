from collections.abc import Iterable
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from contracts.snapshot import Snapshot
from contracts.tables import Tables
from schemas._base import StrictModel

from .queries import ProjectHit


class GraphStore(Protocol):
    def rebuild(self, snapshot: Snapshot, spatial: Tables) -> None: ...
    def get_node(self, key: UUID) -> StrictModel: ...
    def neighbors(self, key: UUID, relation: str | None = None) -> list[UUID]: ...
    def get_subgraph(self, keys: Iterable[UUID]) -> dict[UUID, list[tuple[str, UUID]]]: ...
    def query_projects(
        self, *, states: frozenset[str] = frozenset({"WA"}), u_limit: Decimal, th_limit: Decimal
    ) -> list[ProjectHit]: ...
