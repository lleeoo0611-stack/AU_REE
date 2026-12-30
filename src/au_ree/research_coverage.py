"""Coverage views over the read-only national audit. Count evidence, never sum resources."""

from datetime import datetime
from typing import Any

from extraction.logical_evidence import fingerprint
from ingestion.national_roster import ResearchProject
from resolution.estimate_linkage import link_estimates

_UNSUPPORTED = ("Geological type", "MREO", "NdPr", "U", "Th", "Contained TREO")
_MEASURES = ("Resource classification", "Tonnage", "TREO")


def project_coverage(
    project: ResearchProject, documents: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    pid = str(project.project_id)
    docs = [d for d in documents.values() if pid in d["events"]]
    events = {eid: day for d in docs for eid, day in d["events"][pid].items()}
    rows = [r for d in docs for r in d["rows"]]
    assigned = [r for r in rows if r["project_id"] == pid]
    unpaired = [t for d in docs for t in d["unresolved"] if t["project_id"] == pid]
    available = [d for d in docs if d["readable"]]
    ambiguous = [r for r in rows if not r["project_id"]]
    direct = [r for r in assigned if r["direct"]]
    contextual = [
        r
        for r in assigned
        if r["contextual"] and r["kind"] == "MINERAL_RESOURCE" and r["level"] != "D"
    ]
    links = link_estimates(direct, documents)
    versions = links["versions"]

    missing = (
        "SOURCE_MISSING"
        if not docs
        else "AMBIGUOUS"
        if ambiguous or assigned
        else "EXTRACTION_FAILED"
    )
    evidence = "DIRECT_EVIDENCE" if direct else "CONTEXTUAL_EVIDENCE" if contextual else missing
    fields = {s: "NOT_IMPLEMENTED" for s in _UNSUPPORTED}
    fields["Project"] = "DIRECT_EVIDENCE" if assigned or unpaired else missing
    fields["Development stage"] = (
        "CONTEXTUAL_EVIDENCE" if project.stage != "UNKNOWN" else "NOT_IMPLEMENTED"
    )
    if project.geology != "UNKNOWN":
        fields["Geological type"] = "CONTEXTUAL_EVIDENCE"
    for field, prop in (
        ("Deposit", "deposit_candidate"),
        ("Estimate effective date", "effective"),
        ("Cut-off grade", "cutoff"),
    ):
        fields[field] = (
            "DIRECT_EVIDENCE"
            if any(r[prop] for r in direct)
            else "CONTEXTUAL_EVIDENCE"
            if any(r[prop] for r in contextual)
            else "AMBIGUOUS"
            if assigned
            else missing
        )
    fields.update(dict.fromkeys(_MEASURES, evidence))
    resources = {r["table_id"] for r in assigned + unpaired if r["kind"] == "MINERAL_RESOURCE"}
    return dict(
        name=project.name,
        state=project.state,
        issuer=project.issuer,
        roster_citations=[fingerprint(c.source, c.locator) for c in project.evidence],
        occurrences=len(events),
        available=sum(len(d["events"][pid]) for d in available),
        readable=len(available),
        unique=len(docs),
        duplicates=len(events) - len(docs),
        latest=max(events.values(), key=datetime.fromisoformat, default=None),
        parsed=sum(bool(d["selected"]) and not d["errors"] for d in docs),
        candidates=sum(len(d["selected"]) for d in docs),
        resource_tables=len(resources),
        assigned=len(assigned),
        unqualified=len(assigned) - len(direct) - len(contextual),
        matched_rows=sum(not r["contextual"] for r in assigned),
        contextual_rows=sum(r["contextual"] for r in assigned),
        direct=len(direct),
        native=sum("NATIVE" in r["readers"] for r in direct),
        contextual=len(contextual),
        ambiguous=len(ambiguous),
        unresolved=sum(len(d["unresolved"]) for d in docs),
        failures=sum(bool(d["errors"]) for d in docs),
        candidates_only=not direct and bool(contextual),
        partial_documents=not versions and len({r["sha256"] for r in direct}) > 1,
        complete_core=bool(versions),
        **links,
        fields=fields,
    )
