"""Research coverage only. A page co-mention is a search lead, never a numerical result."""

import json
import re
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any
from unicodedata import normalize

from .documents import Event
from .pilot import Candidate, Pilot

EVIDENCE = Path("config/pilot_evidence.json")
METRICS = Path("tests/evaluation/jorc_metrics.json")
GIS = Path("tests/evaluation/pilot_observations.json")
ROSTER = Path("config/pilot.json")

# Field order also defines the work queue order. Grade bases are deliberately disjoint.
SEARCH = {
    "RESOURCE": {
        "estimate_date": r"as (?:at|of)|effective date",
        "category": r"measured|indicated|inferred",
        "tonnage": r"tonnes|tonnage|[0-9.,]+\s*Mt|(?<=\()Mt(?=\))",
        "treo": r"TREO(?!\s*[-−+/]|\s+excl)",
        "cutoff": r"cut[ -]?off|COG",
        "contained_treo": r"contained (?:T?REO|rare earth)",
        "treo_no_ce": r"TREO\s*(?:[-−]|excl\w*)\s*Ce(?:O2)?",
        "treo_y": r"TREO\s*\+\s*Y2O3",
        "mreo": r"MREO|Magnet(?:ic)? REO",
        "ndpr": r"NdPr|Nd2O3\s*\+\s*Pr6O11",
        "nd2o3": "Nd2O3",
        "pr6o11": "Pr6O11",
        "dy2o3": "Dy2O3",
        "tb4o7": "Tb4O7",
        "u": r"uranium|U\s*\(?ppm",
        "th": r"thorium|Th\s*\(?ppm",
        "geology": r"carbonatite|ionic adsorption|ion adsorption|clay.hosted|mineral sands|alkaline intrusion",
    },
    "METALLURGY": {
        "recovery": r"recover(?:y|ies)",
        "leach": r"leach(?:ing)?",
        "acid": r"acid consumption",
    },
    "STUDY": {"stage": r"scoping study|feasibility study|PFS|DFS"},
    "GIS": {
        "tenement": r"tenements?|mining lease",
        "port": "port",
        "rail": r"rail(?:way)?",
        "grid": r"power grid|transmission line",
    },
}
FIELDS = {
    k: re.compile(r"\b(?:" + expr + r")\b", re.I)
    for group in SEARCH.values()
    for k, expr in group.items()
}
PRIOR_FIELDS = {
    "tonnage_mt": "tonnage",
    "tonnage_t": "tonnage",
    "treo_ppm": "treo",
    "treo_pct": "treo",
    "treo_y_ppm": "treo_y",
    "treo_no_ce_ppm": "treo_no_ce",
    "contained_kt": "contained_treo",
    "contained_t": "contained_treo",
}


def _index(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index = {r["project_id"]: r for r in rows}
    if len(index) != len(rows):
        raise ValueError("Duplicate project evidence")
    return index


def baseline(evidence: Path = EVIDENCE) -> tuple[list[Candidate], dict[str, dict[str, Any]]]:
    roster = Pilot.model_validate_json(ROSTER.read_bytes()).candidates
    raw = evidence.read_bytes()
    pilot = json.loads(raw)
    metrics = json.loads(METRICS.read_bytes())["pilot"]
    if metrics["run"]["manifest"] != sha256(raw).hexdigest():
        raise ValueError("Changed evaluation manifest")
    prior = _index(pilot["projects"])
    scores = _index(metrics["results"])
    gis = _index(json.loads(GIS.read_bytes())["projects"])
    if (
        set(prior) != {str(p.project_id) for p in roster}
        or gis.keys() != prior.keys()
        or set(scores) != {k for k, v in prior.items() if v["scope"] == "RESOURCE_WINDOW"}
    ):
        raise ValueError("Incomplete project evidence")
    for project in roster:
        pid = str(project.project_id)
        row = prior[pid]
        if (row["issuer"], row["project"], row["jurisdiction"]) != (
            project.issuer,
            project.project_name,
            project.state,
        ):
            raise ValueError("Project identity mismatch")
        fields = {}
        if pid in scores:
            grade = scores[pid]
            if row["document_sha256"] != grade["document_sha256"] or grade["expected"] != len(
                row["fields"]
            ):
                raise ValueError("Score source mismatch")
            for name in row["fields"]:
                field = PRIOR_FIELDS[name]
                if grade["exact"] and grade["checks_clear"]:
                    fields[field] = grade["status"]
                elif grade["status"] == "CONTAINED_UNIT_CONFLICT" and field == "contained_treo":
                    fields[field] = "UNIT_CONFLICT"
                elif grade["status"] == "BASIS_UNCONFIRMED":
                    fields[field] = "BASIS_CONFLICT"
                else:
                    fields[field] = "EXTRACTION_FAILED"
        if gis[pid]["titles"]:
            fields["tenement"] = "OBSERVATION_ONLY"
        for name in gis[pid]["nearest"] or {}:
            fields[name] = "OBSERVATION_ONLY"
        row["prior_fields"] = fields
    return roster, prior


def _name(text: str) -> str:
    return re.sub(r"[\W_]+", " ", normalize("NFKC", text).casefold()).strip()


def scanner(roster: list[Candidate]) -> Callable[[str, list[str]], dict[str, dict[str, int]]]:
    names: dict[tuple[str, str], str] = {}
    for p in roster:
        for name in [p.project_name, *p.aliases]:
            key = (p.issuer, _name(name))
            if not key[1] or names.setdefault(key, str(p.project_id)) != str(p.project_id):
                raise ValueError("Ambiguous project alias")

    def inspect(symbol: str, pages: list[str]) -> dict[str, dict[str, int]]:
        found: dict[str, dict[str, int]] = {}
        for number, page in enumerate(pages, 1):
            body = " " + _name(page) + " "
            ids = {
                pid
                for (ticker, label), pid in names.items()
                if ticker == symbol and " " + label + " " in body
            }
            for pid in sorted(ids):
                hits = found.setdefault(pid, {})
                hits.setdefault("mention", number)
                # A multi-project page cannot assign a field to one of its projects.
                if len(ids) == 1:
                    text = " ".join(normalize("NFKC", page).split())
                    for field, pattern in FIELDS.items():
                        if field not in hits and pattern.search(text):
                            hits[field] = number
        return found

    return inspect


def plan(
    roster: list[Candidate], prior: dict[str, dict[str, Any]], events: list[Event]
) -> dict[str, dict[str, Any]]:
    matrix = {}
    for project in roster:
        pid = str(project.project_id)
        base = prior[pid]
        matches = [
            e for e in events if e.status in {"REGISTERED", "OBSERVED_ONLY"} and pid in e.mentions
        ]
        hits = {key for e in matches for key in e.mentions[pid]}
        fields = {key: "SEARCH_HIT" if key in hits else "INSUFFICIENT_EVIDENCE" for key in FIELDS}
        fields.update(base["prior_fields"])
        # Search only for unavailable or contradictory evidence. Route page hits
        # to extraction and keep scoped literal rows separate from verified data.
        search = {
            kind: [
                key
                for key in keys
                if fields[key]
                in {
                    "INSUFFICIENT_EVIDENCE",
                    "UNIT_CONFLICT",
                    "BASIS_CONFLICT",
                    "EXTRACTION_FAILED",
                    "OBSERVATION_ONLY",
                }
            ]
            for kind, keys in SEARCH.items()
        }
        # A first hit alone cannot establish a value. Look for independent support.
        for kind, keys in SEARCH.items():
            search[kind].extend(key for key in keys if fields[key] == "SEARCH_HIT")
        matrix[pid] = dict(
            project=project.project_name,
            issuer=project.issuer,
            state=project.state,
            scope=base["scope"],
            exclusion=base["exclusion"],
            baseline_sha256=base["document_sha256"],
            registered=len({e.sha256 for e in matches if e.occurrence_id}),
            documents=len({e.sha256 for e in matches}),
            including_baseline=len({e.sha256 for e in matches} | {base["document_sha256"]}),
            extract=[name for name in fields if fields[name] == "SEARCH_HIT"],
            priority="CHECK_ASSET_TYPE"
            if base["exclusion"] in {"REFINERY_NOT_DEPOSIT", "REGIONAL_HM_NOT_PROJECT_TREO"}
            else "RESOLVE_CONFLICT"
            if any(v in {"UNIT_CONFLICT", "BASIS_CONFLICT"} for v in fields.values())
            else "FIND_MRE"
            if base["scope"] != "RESOURCE_WINDOW"
            else "CHECK_SCOPE",
            fields=fields,
            search=search,
        )
    return matrix
