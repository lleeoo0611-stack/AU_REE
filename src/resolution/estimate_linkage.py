"""Deterministic links between observed research scopes, without pooling their fields."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from extraction.logical_evidence import fingerprint

Record = dict[str, Any]


@dataclass(frozen=True)
class _Scope:
    row: Record
    # Compare only the same classification, role, domain and printed scales.
    readings: dict[tuple[str, str], set[str]]
    signature: str

    @classmethod
    def collect(cls, rows: list[Record]) -> "_Scope":
        readings: dict[tuple[str, str], set[str]] = defaultdict(set)
        for r in rows:
            readings[r["detail_key"], r["scale_key"]].add(r["literal_signature"])
        return cls(
            rows[0], dict(readings), fingerprint(sorted(r["literal_signature"] for r in rows))
        )


def _compare(a: _Scope, b: _Scope) -> str:
    x, y = a.row, b.row

    def differs(key: str) -> bool:
        return x[key] is not None and y[key] is not None and x[key] != y[key]

    if any(
        differs(k)
        for k in ("project_id", "kind", "deposit_candidate", "effective", "resource_domain")
    ):
        return "DISTINCT_ESTIMATE"
    if any(differs(k) for k in ("measurement_basis", "cutoff", "qualifiers")):
        return "DISTINCT_SCENARIO"
    if not x["version"] or not y["version"] or x["version"] != y["version"]:
        return "POSSIBLE_MATCH" if a.signature == b.signature else "UNRESOLVED"
    common = a.readings.keys() & b.readings.keys()
    if any(a.readings[k] != b.readings[k] for k in common):
        return "CONFLICT"
    # A difference of scale needs separate authority for a conversion. Missing
    # rows do not contradict the source. No union is used to certify a version.
    slots = {k[0] for k in a.readings} & {k[0] for k in b.readings}
    if slots - {k[0] for k in common}:
        return "POSSIBLE_MATCH"
    if (
        a.signature == b.signature
        and x["sha256"] != y["sha256"]
        and x["published"] < y["published"]
    ):
        return "REPRINT"
    return "SAME_ESTIMATE"


def _candidates(
    scopes: dict[str, _Scope], documents: dict[str, Record]
) -> dict[tuple[str, str], set[str]]:
    """Block on positive keys. Never create an index bucket for a missing value."""
    blocks: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    by_doc: dict[str, list[str]] = defaultdict(list)
    pairs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for key, s in scopes.items():
        row = s.row
        by_doc[row["sha256"]].append(key)
        for reason, value in (
            ("deposit", row["deposit_candidate"]),
            ("date", row["effective"]),
            ("content", s.signature),
            ("scenario", row["scenario"] if row["cutoff"] else None),
            ("document", row["sha256"]),
        ):
            if value:
                block = blocks[row["project_id"], reason, value]
                for prior in block:
                    pairs[prior, key].add(reason)
                block.append(key)
    order = {k: i for i, k in enumerate(scopes)}
    for doc, keys in by_doc.items():
        for cited in documents[doc].get("cited_documents", ()):
            for k in keys:
                for other in by_doc.get(cited, []):
                    if k != other:
                        left, right = sorted((k, other), key=order.__getitem__)
                        pairs[left, right].add("citation")
    return pairs


def link_estimates(rows: list[Record], documents: dict[str, Record]) -> Record:
    """Return evidence membership and relationships, never a formal selection."""
    grouped: dict[str, list[Record]] = defaultdict(list)
    for row in rows:
        grouped[row["scope_id"]].append(row)
    scopes = {
        k: _Scope.collect(grouped[k])
        for k in sorted(grouped, key=lambda k: (grouped[k][0]["published"], k))
    }
    conflicts = {
        s.row["version"]
        for s in scopes.values()
        if s.row["version"] and any(len(r) > 1 for r in s.readings.values())
    }
    relations: list[Record] = []
    order = {k: i for i, k in enumerate(scopes)}
    pairs = _candidates(scopes, documents)
    for a, b in sorted(pairs, key=lambda pair: (order[pair[0]], order[pair[1]])):
        blocks = pairs[a, b]
        status = _compare(scopes[a], scopes[b])
        version = scopes[b].row["version"]
        if status == "CONFLICT":
            conflicts.add(version)
        relations.append(dict(parent=a, scope=b, status=status, blocks=sorted(blocks)))

    families: dict[str, set[str]] = defaultdict(set)
    versions: dict[str, set[str]] = defaultdict(set)
    members = []
    unmatched = 0
    for key, s in scopes.items():
        r = s.row
        family, version = r["estimate_identity"], r["version"]
        if version in conflicts:
            state = "CONFLICT"
        elif family:
            families[family].add(r["sha256"])
            if version:
                versions[version].add(r["sha256"])
            state = "COMPLETE" if version else "IDENTIFIED"
        else:
            state = "UNRESOLVED"
            unmatched += 1
        members.append(
            dict(
                scope=key,
                document=r["sha256"],
                candidate=r["estimate_candidate"],
                identity=family,
                version=version,
                status=state,
                evidence=sorted(v["candidate_id"] for v in grouped[key]),
            )
        )

    # One reprint occurrence per subsequent scope, even if several sources
    # repeat it. Keep every source pair for provenance and conflict inspection.
    reprints: dict[str, Record] = {}
    for link in relations:
        a, b = link["parent"], link["scope"]
        x, y = scopes[a].row, scopes[b].row
        if (x["version"] in conflicts or y["version"] in conflicts) and link["status"] in {
            "SAME_ESTIMATE",
            "REPRINT",
            "POSSIBLE_MATCH",
        }:
            link["status"] = "UNRESOLVED"
        if (
            x["sha256"] == y["sha256"]
            or scopes[a].signature != scopes[b].signature
            or link["status"] not in {"REPRINT", "POSSIBLE_MATCH"}
        ):
            continue
        status = "REPRINT" if link["status"] == "REPRINT" else "POSSIBLE_REPRINT"
        if b not in reprints or (status == "REPRINT" and reprints[b]["status"] != "REPRINT"):
            reprints[b] = dict(parent=a, scope=b, version=y["version"], status=status)
    return dict(
        identified_estimates=len(families),
        identity_sources={k: sorted(v) for k, v in families.items()},
        versions=len(versions),
        version_ids=sorted(versions),
        version_sources={k: sorted(v) for k, v in versions.items()},
        distinct_details=len(
            {(r["version"], r["literal_signature"]) for r in rows if r["version"] in versions}
        ),
        unresolved_versions=sum(s.row["version"] not in versions for s in scopes.values()),
        version_conflicts=sorted(conflicts),
        unresolved_scopes=unmatched,
        scenarios=len({s.row["scenario"] for s in scopes.values() if s.row["version"] in versions}),
        reprints=sum(link["status"] == "REPRINT" for link in reprints.values()),
        reprint_links=list(reprints.values()),
        memberships=members,
        relationships=relations,
        publishable_versions=0,
        publication_checked=False,
    )
