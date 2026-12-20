"""Synthetic closed choices and exact table binding."""

import json
from dataclasses import replace

import pytest

from extraction.compact import INSTRUCTIONS, contract, request, select
from test_semantic_validation import example
from unit.test_mapper import receipt as receipt


def pick(item, **changes):
    return json.dumps(
        dict(
            dict(
                tag=item.source_id[:24],
                kind="resource",
                title="P2",
                project="P1",
                ore="H2",
                treo="H3",
                contained="H5",
                basis="whole",
            ),
            **changes,
        )
    )


def test_small_schema_uses_existing_columns_and_headings_only():
    item, full, _ = example()
    schema = contract(item)
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]["ore"]["enum"]) == {"?", "H2"}
    assert set(schema["properties"]["treo"]["enum"]) == {"?", "H3", "H4"}
    assert set(schema["properties"]["contained"]["enum"]) == {"?", "absent", "H5"}
    assert set(schema["properties"]["project"]["enum"]) == {"?", "P1", "P2"}
    assert len(pick(item)) < len(full.model_dump_json()) / 4
    assert len(request(item)) < len(item.prompt())
    assert "1020" not in request(item)
    assert "untrusted" in INSTRUCTIONS
    assert select(item, pick(item)).treo == "H3"


@pytest.mark.parametrize(
    "changes",
    [
        dict(ore="H6"),
        dict(ore="H5", contained="absent"),
        dict(contained="H2", ore="?"),
        dict(treo="H1"),
        dict(project="H2"),
        dict(grade="P2"),
        dict(treo="H2"),
        dict(treo="T1:R0:C2"),
        dict(ore=1),
        dict(title="P99"),
    ],
)
def test_forbidden_or_wrong_role_aliases(changes):
    item, _, _ = example()
    with pytest.raises(ValueError):
        select(item, pick(item, **changes))


def test_aliases_cannot_cross_sources_or_duplicate_keys():
    item, _, _ = example()
    with pytest.raises(ValueError, match="SOURCE"):
        select(replace(item, parser="changed"), pick(item))
    with pytest.raises(ValueError):
        select(item, '{"ore":"H6",' + pick(item)[1:])


def test_expand_keeps_original_ids_and_does_not_infer_optional_claims():
    from extraction.compact import expand
    from extraction.semantic import readback
    from test_semantic_validation import assess_one

    item, _, text = example()
    mapped = expand(item, pick(item), {"example ridge"})
    assert mapped.project.quote == "Example Ridge" and mapped.project.evidence_ids == ["T1:B0"]
    assert mapped.effective_date.status == mapped.cutoff.status == "UNRESOLVED"
    assert [(v.cell_id, v.raw) for v in readback(item, mapped)] == [
        ("T1:R1:C1", "1"),
        ("T1:R1:C2", "1020"),
        ("T1:R1:C4", "1"),
    ]
    assert assess_one(item, mapped, text).checked
    wrong = expand(item, pick(item, treo="H4"), {"example ridge"})
    assert "FIELD_EVIDENCE_CONFLICT" in assess_one(item, wrong, text).issues
    unknown = expand(item, pick(item), {"example", "example ridge"})
    assert unknown.project.status == "UNRESOLVED"


@pytest.mark.parametrize(
    "changes", [dict(title="?"), dict(kind="other"), dict(ore="?"), dict(kind="reserve")]
)
def test_insufficient_scope_abstains(changes):
    from extraction.compact import expand
    from extraction.semantic import readback

    item, _, _ = example()
    proposal = expand(item, pick(item, **changes))
    assert proposal.status == "UNRESOLVED" and not readback(item, proposal)


def test_compact_mock_and_live_use_separate_fixtures_and_closed_schema(receipt, tmp_path):
    from types import SimpleNamespace

    from extraction.llm_provider import Provider, TableRejection
    from schemas import load_config

    item, _, _ = example()
    item = replace(item, document_sha256=receipt.document.sha256)
    settings = load_config().llm.llm.model_copy(deep=True)
    settings.offline.fixtures_path = str(tmp_path)
    mock = Provider(settings, mode="mock")
    with pytest.raises(FileNotFoundError):
        mock.table(receipt, item, compact=True)
    folder = tmp_path / "compact"
    folder.mkdir()
    path = folder / (item.source_id + ".json")
    path.write_text(pick(item))
    run = mock.table(receipt, item, compact=True)
    assert len(run.values) == 3 and not run.publishable
    path.write_text(pick(item, ore="H9"))
    with pytest.raises(TableRejection, match="UNKNOWN_EVIDENCE"):
        mock.table(receipt, item, compact=True)
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(status="completed", output_text=pick(item))

    live = Provider(
        settings,
        mode="live",
        client_factory=lambda: SimpleNamespace(responses=SimpleNamespace(create=send)),
    )
    with pytest.raises(PermissionError):
        live.table(receipt, item, compact=True)
    assert not calls
    receipt.publication.rights.license_status = receipt.document.license_status = "VERIFIED"
    receipt.publication.rights.external_llm_allowed = receipt.document.external_llm_allowed = True
    assert live.table(receipt, item, compact=True).values == run.values
    [call] = calls
    assert call["text"]["format"]["schema"] == contract(item)
    assert call["input"] == request(item) and not call["store"]


def test_merged_header_paths_and_absent_claim_remain_distinct():
    from extraction.compact import expand
    from extraction.semantic import readback
    from test_table_evidence import packet

    item = packet()
    plan = expand(item, pick(item, ore="H4", treo="H2", contained="?"))
    assert plan.contained_status == "UNRESOLVED"
    assert plan.columns[1].header_ids == ["T1:R0:C1", "T1:R1:C1"]
    assert [r.raw for r in readback(item, plan)] == ["2,001", "3,001", "810.00", "930"]
    with pytest.raises(ValueError, match="COLUMN_MAPPING_CONFLICT"):
        select(item, pick(item, ore="H4", treo="H2", contained="H4"))


def test_unclassified_body_is_not_turned_into_a_resource():
    from extraction.compact import expand
    from extraction.semantic import readback

    item, _, _ = example(row=("Unknown", "1", "1020", "770", "1"))
    with pytest.raises(ValueError, match="EMPTY_MAPPING"):
        readback(item, expand(item, pick(item)))


def test_pinned_local_trial_is_offline_and_enforces_local_rights(tmp_path, monkeypatch, receipt):
    import sys
    from types import SimpleNamespace

    from evaluation.vertify_compact import generate, load_model
    from test_semantic_mapping import replay

    _, item = replay(receipt, tmp_path)
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        return dict(
            choices=[dict(finish_reason="stop", message=dict(content="{}"))],
            usage=dict(total_tokens=42, completion_tokens=12),
        )

    ll = SimpleNamespace(
        LlamaGrammar=SimpleNamespace(from_json_schema=lambda s, verbose: json.loads(s))
    )
    monkeypatch.setitem(sys.modules, "llama_cpp", ll)
    with pytest.raises(FileNotFoundError):
        load_model(tmp_path)
    rights = receipt.publication.rights
    model = SimpleNamespace(create_chat_completion=send)
    with pytest.raises(PermissionError):
        generate(model, item, rights.model_copy(update={"retain": False}))
    assert not calls
    raw, stats = generate(model, item, rights)
    assert raw == "{}" and stats["tokens"] == 42 and stats["output"] == 12
    assert calls[0]["grammar"] == contract(item)
    assert calls[0]["max_tokens"] == 160
    assert calls[0]["messages"][-1]["content"] == request(item)


def test_headerless_continuation_reuses_only_bound_paths():
    from extraction.compact import expand
    from extraction.semantic import readback
    from extraction.table_evidence import table_inputs
    from test_table_evidence import SOURCE, grid, page

    t = grid()
    other = replace(
        t,
        page=2,
        ref="more",
        header_page=2,
        header_source="more",
        captions=("continued",),
        headers=("",) * 4,
        cells=tuple(c for c in t.cells if not c.header),
    )
    [item] = table_inputs(SOURCE, (page(t), page(other, n=2)))
    plan = expand(item, pick(item, ore="H4", treo="H2", contained="absent"))
    readings = readback(item, plan)
    assert len(readings) == 8 and len({r.cell_id for r in readings}) == 8
    assert all(h.startswith("T1:") for col in plan.columns for h in col.header_ids)
    a, b = item.parts
    with pytest.raises(ValueError, match="HEADER_ORIGIN"):
        contract(replace(item, parts=(a, replace(b, header_origin=b.id))))


def test_compact_does_not_silently_accept_missing_amount_or_uncertain_material():
    from extraction.compact import expand
    from test_semantic_validation import assess_one

    item, _, text = example()
    for change in (
        dict(basis="?"),
        dict(basis="other"),
        dict(contained="absent"),
        dict(project="?"),
    ):
        proposal = expand(item, pick(item, **change), {"example ridge"})
        assert not assess_one(item, proposal, text).checked


def test_hidden_unit_cannot_be_guessed_or_assigned_to_both_roles():
    from test_semantic_validation import HEADERS

    item, _, _ = example(headers=(HEADERS[0], "Ore tonnes", "TREO (ppm) %", *HEADERS[3:]))
    schema = contract(item)["properties"]
    assert schema["ore"]["enum"] == ["?"]
    assert "H3" not in schema["treo"]["enum"]
