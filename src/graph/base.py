from collections.abc import Iterable
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from schemas._base import StrictModel
from storage.geopackage import Tables
from storage.snapshot import Snapshot

from .queries import ProjectHit


class GraphStore(Protocol):
    def rebuild(self, snapshot: Snapshot, spatial: Tables) -> None: ...
    def get_node(self, key: UUID) -> StrictModel: ...
    def neighbors(self, key: UUID, relation: str | None = None) -> list[UUID]: ...
    def get_subgraph(self, keys: Iterable[UUID]) -> dict[UUID, list[tuple[str, UUID]]]: ...
    def query_projects(self, *, u_limit: Decimal, th_limit: Decimal) -> list[ProjectHit]: ...
