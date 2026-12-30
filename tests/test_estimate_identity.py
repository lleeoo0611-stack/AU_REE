"""Synthetic evidence for cross-document estimate identity, independent of layout."""

from dataclasses import asdict, replace
from datetime import date
from hashlib import sha256

import pytest

from au_ree.relation_audit import relation_rows
from au_ree.research_coverage import project_coverage
from extraction.table_relations import extract_python
from ingestion.national_roster import load_roster
from test_research_coverage import table
from test_table_relations import panel, with_passages

PROJECT = load_roster().projects[0]


def observation(doc="a", *, prefix="", day="2024-01-10", cut="200", value="9891", **kwargs):
    digest = sha256(doc.encode()).hexdigest()
    grid = table(digest, kwargs.get("project", PROJECT).name, value=value, day=day, cut=cut)
    label = prefix + grid.parts[0].context[0].text
    if cut is None:
        label = label.split(" cut-off")[0]
    return read(with_passages(grid, ("CAPTION", label)), **kwargs)[0]


def read(grid, *, project=PROJECT, published="2025-03-12"):
    out = extract_python(grid)
    page = grid.parts[0].page
    assert out.matches
    converted = relation_rows(
        out,
        [""] * page,
        {project.project_id: project.names},
        {project.project_id},
        date.fromisoformat(published),
        unresolved=[],
    )
    return [
        dict(**asdict(row), **proof, sha256=grid.document_sha256, published=published)
        for row, proof in converted
    ]


def coverage(*rows):
    docs = {}
    for r in rows:
        doc = docs.setdefault(
            r["sha256"],
            dict(
                events={r["project_id"]: {r["sha256"]: r["published"]}},
                rows=[],
                unresolved=[],
                selected=[1],
                readable=True,
                errors=[],
            ),
        )
        doc["rows"].append(r)
    return project_coverage(PROJECT, docs)


@pytest.mark.parametrize(
    ("prefix", "day", "cut", "value", "versions", "reprints", "conflicts"),
    [
        ("Table 1: ", "2024-01-10", "200", "9891", 1, 1, 0),
        ("Table 7: ", "2024-01-10", "200", "9891", 1, 1, 0),
        ("Table 1: ", "10 January 2024", "200", "9891", 1, 1, 0),
        ("Table 7: ", "2024-01-10", "200", "9920", 0, 0, 1),
        ("Table 1: ", "2024-01-10", "240", "9891", 2, 0, 0),
    ],
)
def test_semantic_identity_not_caption(prefix, day, cut, value, versions, reprints, conflicts):
    original = observation(prefix="Table 1: ")
    other = observation("b", prefix=prefix, day=day, cut=cut, value=value, published="2026-03-12")
    assert original["anchor_id"] != other["anchor_id"]
    assert original["direct"] and other["direct"]
    x = coverage(original, other)
    assert (x["versions"], x["reprints"], len(x["version_conflicts"])) == (
        versions,
        reprints,
        conflicts,
    )


def sample(
    doc="x",
    *,
    caption=None,
    deposit="South",
    page=1,
    reverse=False,
    omit=False,
    unit="Tonnes Mt",
    published="2025-01-01",
):
    rows = [("Deposit", "Class", unit, "TREO ppm"), (deposit, "Indicated", "871", "9,891.0")]
    if not omit:
        rows.append((deposit, "Inferred", "254", "2100"))
    if reverse:
        rows = [tuple(reversed(record)) for record in (rows[0], *rows[:0:-1])]
    grid = panel(*rows)
    title = caption or f"{PROJECT.name} Mineral resources as at 2024-01-10 cut-off 200 ppm TREO"
    grid = with_passages(grid, ("CAPTION", title))
    part = replace(grid.parts[0], page=page)
    return read(
        replace(grid, document_sha256=sha256(doc.encode()).hexdigest(), parts=(part,)),
        published=published,
    )


def test_reordered_matrix_and_repeated_sources():
    original = sample()
    later = sample(
        "copy",
        page=4,
        reverse=True,
        unit="Million tonnes",
        published="2026-01-01",
        caption=f"ＴＡＢＬＥ IV.  {PROJECT.name.upper()}   Mineral Resource Estimate\nAs of 10th Jan., 2024 cut off 200.00 ppm TREO",
    )
    output = coverage(*original, *later)
    assert output["identified_estimates"] == output["versions"] == output["reprints"] == 1
    assert output["distinct_details"] == 2 and output["direct"] == 4
    assert len(output["version_sources"][original[0]["version"]]) == 2
    assert len({e for m in output["memberships"] for e in m["evidence"]}) == 4
    assert not output["publication_checked"] and not output["publishable_versions"]
    assert original[0]["version"] == later[0]["version"]


def test_complementary_rows_are_not_conflicts_or_full_reprints():
    rows = sample()
    x = coverage(*rows, observation())
    assert x["relationships"][0]["status"] == "SAME_ESTIMATE"
    assert x["versions"] == 1 and not x["reprints"] and not x["version_conflicts"]
    assert coverage(*rows, observation(value="348"))["version_conflicts"] == [rows[0]["version"]]


def test_missing_cutoff_is_not_a_bridge():
    missing = observation(cut=None)
    first = observation("b", cut="200")
    second = observation("c", cut="450")
    one = coverage(missing)
    assert one["identified_estimates"] == one["unresolved_versions"] == 1
    assert one["versions"] == 0 and "CUTOFF_UNRESOLVED" in missing["reasons"]
    x = coverage(first, missing, second)
    assert x["identified_estimates"] == 1 and x["versions"] == x["scenarios"] == 2
    assert sorted(r["status"] for r in x["relationships"]) == [
        "DISTINCT_SCENARIO",
        "POSSIBLE_MATCH",
        "POSSIBLE_MATCH",
    ]
    assert one["memberships"][0] in x["memberships"]
    assert not x["reprints"] and all(len(v) == 1 for v in x["version_sources"].values())


def test_missing_dates_publication_and_scope_are_not_defaults():
    first = observation(day="unknown")
    bad = observation("b", day="31 February 2024")
    future = observation("c", day="2030-01-01")
    other = observation("d", value="203", day="unknown")
    x = coverage(first, bad, future, other)
    assert not x["identified_estimates"] and not x["versions"]
    assert "EFFECTIVE_DATE_CONFLICT" in future["reasons"]
    assert "UNRESOLVED" in {r["status"] for r in x["relationships"]}
    grid = panel(("Class", "Tonnes Mt", "TREO ppm"), ("Indicated", "871", "9891"))
    row = read(
        with_passages(
            grid,
            ("CAPTION", f"{PROJECT.name} Mineral resources as at 2024-01-10 cut-off 200 ppm TREO"),
        )
    )[0]
    assert row["direct"] and not row["deposit_candidate"] and not row["estimate_identity"]


@pytest.mark.parametrize(
    "change", ["deposit", "date", "domain", "oxide", "scope", "project", "reserve", "target"]
)
def test_distinguishing_evidence(change):
    first = observation()
    if change == "project":
        second = observation("b", project=load_roster().projects[1])
        assert second["project_id"] != first["project_id"]
    elif change == "date":
        second = observation("b", day="2024-01-11")
    elif change == "deposit":
        second = sample(deposit="North")[0]
    else:
        kind = {"target": "Exploration Target", "reserve": "Ore Reserve"}.get(
            change, "Mineral resources"
        )
        extra = {"domain": " saprolite", "scope": " open pit", "oxide": " - CeO2"}.get(change, "")
        second = sample(
            caption=f"{PROJECT.name} {kind} as at 2024-01-10 cut-off 200 ppm TREO{extra}"
        )[0]
    assert second["version"] != first["version"]
    if change in {"reserve", "target"}:
        assert not second["direct"]
    else:
        from resolution.estimate_linkage import link_estimates

        x = link_estimates([first, second], {r["sha256"]: {} for r in (first, second)})
        assert x["versions"] == 2 and not x["version_conflicts"]
        if change in {"domain", "scope"}:
            # Silence on one side cannot certify a difference either.
            assert {rel["status"] for rel in x["relationships"]} == {"POSSIBLE_MATCH"}
            assert not x["reprints"]
            stated = observation("stated", prefix="Fresh underground ")
            pair = coverage(stated, second)
            assert pair["versions"] == 2
            assert pair["relationships"][0]["status"] == "DISTINCT_SCENARIO"
        elif change == "project":
            assert not x["relationships"]
        else:
            assert x["relationships"][0]["status"].startswith("DISTINCT_")


def test_order_and_incremental_identity():
    initial = observation()
    copy = observation("b", published="2026-01-01")
    other = observation("c", day="2024-01-11")
    keys = ["version_ids", "memberships", "relationships", "reprint_links", "identity_sources"]
    outputs = [
        coverage(*seq)
        for seq in [(initial, copy, other), (copy, initial, other), (other, copy, initial)]
    ]
    for k in keys:
        assert outputs[0][k] == outputs[1][k] == outputs[2][k]
    assert coverage(initial)["memberships"][0] in outputs[0]["memberships"]
    assert set(coverage(initial)["version_ids"]) < set(outputs[0]["version_ids"])
    revised = observation("d", value="242", published="2026-02-01")
    quarantine = coverage(initial, copy, revised)
    assert not quarantine["versions"] and not quarantine["reprints"]
    assert {m["status"] for m in quarantine["memberships"]} == {"CONFLICT"}


def test_compatible_units_only_when_authorized_and_aggregation_roles():
    from contracts.snapshot import config
    from domain.basis import resolve_basis
    from resolution.estimate_identity import canonical, measurement_key, reading_keys
    from validation.units import UnitNormalizer

    reader = UnitNormalizer(config().domain)

    def scaled(ore, grade):
        a = reader.resource_field("tonnage_mt", *ore)
        b = reader.resource_field("treo_ppm", *grade)
        return reading_keys(
            "INFERRED",
            "DETAIL",
            (str(a.normalized_value), str(b.normalized_value)),
            [a.normalized_unit, b.normalized_unit],
        )

    assert scaled(("1", "Mt"), ("1", "%")) == scaled(("1000", "kt"), ("10000", "ppm"))
    assert measurement_key(resolve_basis("TREO ppm")) != measurement_key(
        resolve_basis("Soluble TREO ppm")
    )
    assert canonical("ＴＲＥＯ − CeO₂") != canonical("TREO + CeO₂")
    assert (
        len(
            {
                reading_keys(k, r, ("1", "1"), ["Mt", "ppm"])["detail_key"]
                for k, r in [
                    ("PROVED", "DETAIL"),
                    ("PROBABLE", "DETAIL"),
                    ("TOTAL", "TOTAL"),
                    ("TOTAL", "SUBTOTAL"),
                ]
            }
        )
        == 4
    )
    first = sample(omit=True)[0]
    other = sample("other", omit=True, unit="Thousand tonnes")[0]
    x = coverage(first, other)
    assert x["relationships"][0]["status"] == "POSSIBLE_MATCH" and not x["reprints"]


def test_citation_is_a_lead_not_a_replacement_date(tmp_path):
    import json

    from au_ree.research_audit import research_receipts
    from ingestion.registry import Registry
    from resolution.estimate_linkage import link_estimates
    from test_research_coverage import source

    reg = Registry(tmp_path)
    ids = [PROJECT.project_id]
    old = source(tmp_path, reg, ids, "old")
    new = source(tmp_path, reg, ids, "new", 20)
    references = [
        dict(
            source="Local/new",
            page=3,
            context_sha256="c" * 64,
            cited_on="2024-02-02",
            candidates=["Local/old", "Local/unregistered"],
            status="AMBIGUOUS",
        )
    ]
    pub = reg.history("Local", "new")[0]
    reg.link_research(pub.occurrence_id, ids, json.dumps({"request": {"references": references}}))
    citations = {}
    list(research_receipts(tmp_path, load_roster(), citations=citations))
    assert citations[new] == {old} and not citations[old]
    x = link_estimates(
        [
            dict(observation(day="unknown"), sha256=old),
            dict(observation("b", day="unknown", value="14"), sha256=new),
        ],
        {d: {"cited_documents": v} for d, v in citations.items()},
    )
    assert "citation" in x["relationships"][0]["blocks"]
    assert x["relationships"][0]["status"] == "UNRESOLVED"
    assert not x["identified_estimates"]
    revision = pub.publication.model_copy(
        update={"revision_of": pub.occurrence_id, "revision_reason": "corrected"}
    )
    corrected = reg.register(tmp_path, "case.pdf", revision)
    assert corrected.publication.revision_of == pub.occurrence_id
    assert len(reg.history("Local", "new")) == 2


def test_context_holds_chemical_signs_and_disallows_ambiguous_time():
    from resolution.estimate_identity import conditions

    def parse(text):
        return conditions([text], (), date(2026, 1, 1), [])

    assert parse("effective date: 10/01/2024") == parse("as of 10 January 2024")
    assert parse("as at 2024-02-01 as at 2024-01-01")[0] is None
    assert parse("published on 20 January 2024")[0] is None
    assert parse("cut-off 200 ppm TREO-CeO2")[1] != parse("cut-off 200 ppm TREO+CeO2")[1]
    assert parse("cut-off 200 ppm TREO cut-off 400 ppm TREO")[1] is None


def test_identity_does_not_depend_on_alias_or_document_locator():
    from resolution.estimate_identity import conditions

    def key(label):
        return conditions([label], (), date(2025, 1, 1), [], aliases={"alias east", "east range"})

    assert key("Table 4A: Alias East Project — Mineral resources") == key(
        "Tbl. 11.4: East Range - MRE"
    )
    assert key("Mineral Resources TREO - CeO2") != key("Mineral Resources TREO CeO2")
    assert key("MRE open pit") != key("MRE underground")
    assert key("2020 annual report")[0] is None


def test_different_compatible_scales_do_not_prove_equality_or_conflict():
    x = sample(omit=True)
    other = sample("other", omit=True, unit="Thousand tonnes")
    changed = sample("changed", omit=True, unit="Thousand tonnes")
    data = coverage(*x, *other, *changed)
    assert not data["version_conflicts"]
    assert [r["status"] for r in data["relationships"]].count("POSSIBLE_MATCH") == 2
    assert not data["reprints"]


def test_identity_resolution_keeps_earlier_undetermined_evidence():
    first = observation(cut=None)
    third = observation("full")
    earlier = coverage(first)["memberships"][0]
    report = coverage(first, third)
    assert earlier in report["memberships"]
    assert earlier["version"] is None and earlier["evidence"] == [first["candidate_id"]]
    assert report["version_sources"] == {third["version"]: [third["sha256"]]}
    assert report["relationships"][0]["status"] == "POSSIBLE_MATCH"
    assert {report["relationships"][0][k] for k in ("scope", "parent")} == {
        m["scope"] for m in report["memberships"]
    }
