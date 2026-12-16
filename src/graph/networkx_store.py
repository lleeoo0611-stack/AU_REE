"""Discardable directed projection. Replace state only after verifying the entire graph."""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any
from uuid import UUID

import networkx as nx  # type: ignore[import-untyped]

from contracts.snapshot import Snapshot, config, validate
from contracts.tables import Tables
from gis.coverage import verified
from schemas import Infrastructure
from schemas._base import StrictModel
from schemas.ontology import ENDPOINTS

from .base import GraphStore
from .queries import ProjectHit, screen


class NetworkXStore(GraphStore):
    def __init__(self) -> None:
        self._g = nx.MultiDiGraph()

    def rebuild(self, snapshot: Snapshot, spatial: Tables) -> None:
        s = snapshot.model_copy(deep=True)
        validate(s)
        sid = s.snapshot_id
        g = nx.MultiDiGraph()
        entities = config().ontology.entities
        docs = {ev.document.document_id: ev.document for ev in reversed(s.events)}
        nodes: list[StrictModel] = [
            *s.projects,
            *s.companies,
            *s.deposits,
            *s.tenements,
            *s.evidence,
            *s.infrastructure,
            *docs.values(),
        ]
        for version in s.versions:
            nodes.extend([version.estimate, *version.rows])
        for item in nodes:
            kind = type(item).__name__
            key = getattr(item, entities[kind].primary_key)
            if key in g:
                raise ValueError("Duplicate graph ID")
            g.add_node(key, kind=kind, record=item)
        edges: list[tuple[UUID, UUID, str, dict[str, Any]]] = []
        for own in s.owns:
            edges.append((own.company_id, own.project_id, "OWNS", own.model_dump()))
        for host in s.hosts:
            edges.append((host.project_id, host.deposit_id, "HOSTS", host.model_dump()))
        for cover in s.covers:
            edges.append((cover.project_id, cover.tenement_id, "COVERS", cover.model_dump()))
        for v in s.versions:
            e = v.estimate
            eid = e.estimate_set_id
            edges.extend(
                [(e.deposit_id, eid, "HAS_ESTIMATE", {}), (eid, e.document_id, "REPORTED_IN", {})]
            )
            if e.supersedes_id:
                edges.append((eid, e.supersedes_id, "SUPERSEDES", dict(scope=e.resource_domain_id)))
            for r in v.rows:
                edges.append((eid, r.resource_id, "CONTAINS", {}))
                for proof in r.evidence_ids:
                    edges.append((r.resource_id, proof, "SUPPORTED_BY", {}))
        for ev in s.evidence:
            edges.append((ev.evidence_id, ev.document_id, "LOCATED_IN", {}))
        origins = {(h.project_id, h.deposit_id, "DEPOSIT_LOCATION") for h in s.hosts}
        origins.update(
            (c.project_id, c.tenement_id, "TENEMENT_BOUNDARY")
            for c in s.covers
            if c.active(s.as_of.date())
        )
        versions = {site.infrastructure_id: site.source_version for site in s.infrastructure}
        trusted = verified(s)
        types = {site.infrastructure_id: site.infrastructure_type for site in s.infrastructure}
        for row in spatial["infrastructure_distances"]:
            site_kind = types.get(UUID(row["infrastructure_id"]))
            eligible = site_kind is not None and (UUID(row["project_id"]), site_kind) in trusted
            if row.get("eligible_for_mcda") != int(eligible) or row.get("coverage_status") != (
                "VERIFIED" if eligible else "PARTIAL"
            ):
                raise ValueError("Graph coverage mismatch")
            if (UUID(row["project_id"]), UUID(row["origin_id"]), row["origin"]) not in origins:
                raise ValueError("Graph origin mismatch")
            if (
                row["snapshot_id"] != str(sid)
                or versions.get(UUID(row["infrastructure_id"])) != row["layer_version"]
            ):
                raise ValueError("Graph layer version mismatch")
            edges.append(
                (UUID(row["project_id"]), UUID(row["infrastructure_id"]), "NEAR_INFRA", row)
            )
        for row in spatial["spatial_features"]:
            if row["snapshot_id"] != str(sid):
                raise ValueError("Graph snapshot mismatch")
            edges.append((UUID(row["deposit_id"]), UUID(row["tenement_id"]), "LOCATED_WITHIN", row))
        for a, b, rel, props in edges:
            if (
                a not in g
                or b not in g
                or (g.nodes[a]["kind"], g.nodes[b]["kind"]) != ENDPOINTS[rel]
            ):
                raise ValueError("Graph endpoint mismatch")
            g.add_edge(a, b, relation=rel, **props)
        if g.number_of_nodes() != len(nodes) or g.number_of_edges() != len(edges):
            raise ValueError("Graph count mismatch")
        g.graph["snapshot"] = s
        g.graph["snapshot_id"] = sid
        self._g = nx.freeze(g)

    @property
    def counts(self) -> tuple[int, int]:
        return len(self._g), self._g.number_of_edges()

    def get_node(self, key: UUID) -> StrictModel:
        record: StrictModel = self._g.nodes[key]["record"]
        return record.model_copy(deep=True)

    def neighbors(self, key: UUID, relation: str | None = None) -> list[UUID]:
        if key not in self._g:
            raise KeyError(key)
        return sorted(
            {
                b
                for _, b, d in self._g.out_edges(key, data=True)
                if relation is None or d["relation"] == relation
            }
        )

    def get_subgraph(self, keys: Iterable[UUID]) -> dict[UUID, list[tuple[str, UUID]]]:
        selected = set(keys)
        if selected - set(self._g):
            raise KeyError("Unknown node")
        return {
            a: sorted(
                (d["relation"], b) for _, b, d in self._g.out_edges(a, data=True) if b in selected
            )
            for a in selected
        }

    def query_projects(
        self, *, states: frozenset[str] = frozenset({"WA"}), u_limit: Decimal, th_limit: Decimal
    ) -> list[ProjectHit]:
        if any(not x.is_finite() or x < 0 for x in (u_limit, th_limit)):
            raise ValueError("Invalid ppm threshold")
        s: Snapshot = self._g.graph["snapshot"]
        results = []
        for p in s.projects:
            if p.state not in states:
                continue
            pid = p.project_id
            ids = {
                eid
                for dep in self.neighbors(pid, "HOSTS")
                for eid in self.neighbors(dep, "HAS_ESTIMATE")
            }
            versions = [v for v in s.versions if v.estimate.estimate_set_id in ids]
            port = None
            for _, key, props in self._g.out_edges(pid, data=True):
                if props["relation"] == "NEAR_INFRA" and props.get("eligible_for_mcda"):
                    site = self.get_node(key)
                    if isinstance(site, Infrastructure) and site.infrastructure_type == "PORT":
                        port = Decimal(props["distance_km"])
            hit = screen(
                pid,
                self._g.graph["snapshot_id"],
                versions,
                s.as_of,
                port,
                u_limit,
                th_limit,
                historical_only=s.historical_only,
            )
            if hit:
                results.append(hit)
        return results
