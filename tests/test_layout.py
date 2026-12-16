"""Synthetic Docling export with hierarchical headers, original units and page anchors."""

import pytest

from extraction.table_parser import parse_layout, rebuild


def cell(r, c, text, header=False, width=1):
    return dict(
        start_row_offset_idx=r,
        end_row_offset_idx=r + 1,
        start_col_offset_idx=c,
        end_col_offset_idx=c + width,
        text=text,
        column_header=header,
    )


def sample():
    doc = dict(pages={}, texts=[], tables=[], pictures=[])
    for n, a, b, x, y in (
        (1, "Total", "- CeO₂", "751", "493"),
        (2, "- CeO₂", "Total", "502", "773"),
    ):
        doc["pages"][str(n)] = {"page_no": n, "size": {"width": 600, "height": 800}}
        prov = [dict(page_no=n, bbox=dict(l=10, t=760, r=590, b=40, coord_origin="BOTTOMLEFT"))]
        for label, text in [
            ("caption", "Table 2. Resource" + (" continued" if n == 2 else "")),
            ("footnote", "* Cut-off 400 ppm"),
        ]:
            doc["texts"].append(
                dict(self_ref=f"#/texts/{len(doc['texts'])}", label=label, text=text, prov=prov)
            )
        doc["tables"].append(
            dict(
                self_ref=f"#/tables/{n - 1}",
                prov=prov,
                captions=[{"$ref": f"#/texts/{2 * n - 2}"}],
                footnotes=[{"$ref": f"#/texts/{2 * n - 1}"}],
                data=dict(
                    num_cols=2,
                    num_rows=3,
                    table_cells=[
                        cell(0, 0, "TREO (ppm)", True, 2),
                        cell(1, 0, a, True),
                        cell(1, 1, b, True),
                        cell(2, 0, x),
                        cell(2, 1, y),
                    ],
                ),
            )
        )
    return doc


def test_t04_reorders_semantically_and_preserves_sources():
    pages = parse_layout(sample())
    (group,) = rebuild(pages)
    assert [t.page for t in group] == [1, 2]
    assert [t.grades()["treo_ppm"][0].text for t in group] == ["751", "773"]
    assert group[1].grades()["treo_no_ce_ppm"][0].col == 0
    assert group[0].headers == ("TREO (ppm) | Total", "TREO (ppm) | - CeO₂")
    assert group[1].notes == ("* Cut-off 400 ppm",)
    assert group[1].box.top == 40
    assert group[0].cells[0].end_col == 2


def test_no_blind_join_or_ambiguous_mapping():
    d = sample()
    d["texts"][2]["text"] = "Table 3. Reserves"
    assert len(rebuild(parse_layout(d))) == 2
    d["tables"][1]["data"]["table_cells"][1]["text"] = "Total"
    with pytest.raises(ValueError, match="duplicate"):
        parse_layout(d)[1].tables[0].grades()


def test_only_explicit_headerless_continuation_inherits():
    d = sample()
    t = d["tables"][1]
    t["data"]["table_cells"] = t["data"]["table_cells"][-2:]
    pages = parse_layout(d)
    (group,) = rebuild(pages)
    assert group[1].headers == group[0].headers
    assert group[1].header_source == group[0].ref
    assert pages[1].tables[0].headers == ("", "")
    t["captions"] = []
    assert len(rebuild(parse_layout(d))) == 2


@pytest.mark.parametrize("fault", ["orphan", "bounds", "multiple", "page_gap"])
def test_corrupt_layout_fails_closed(fault):
    d = sample()
    t = d["tables"][0]
    if fault == "orphan":
        t["captions"] = [{"$ref": "#/texts/404"}]
    elif fault == "bounds":
        t["data"]["table_cells"][0]["end_col_offset_idx"] = 3
    elif fault == "multiple":
        t["prov"] = t["prov"] + d["tables"][1]["prov"]
    else:
        del d["pages"]["1"]
    with pytest.raises(ValueError):
        parse_layout(d)


def test_t04_stop_at_unflagged_second_oxide_panel():
    d = sample()
    data = d["tables"][0]["data"]
    data["num_rows"] = 5
    data["table_cells"] += [cell(3, 0, "H o 2O 3"), cell(3, 1, "Er 2 O 3"), cell(4, 0, "4")]
    table = parse_layout(d)[0].tables[0]
    assert [c.text for c in table.grades()["treo_ppm"]] == ["751"]
    assert table.cells[-1].text == "4"


def test_jorc_section_change_splits_boundary_tables():
    d = sample()
    for i, n in [(0, 2), (2, 3)]:
        b = d["texts"][i].copy()
        b.update(
            self_ref=f"#/texts/{len(d['texts'])}",
            text=f"Section {n} "
            + (
                "Reporting of Exploration Results"
                if n == 2
                else "Estimation and Reporting of Mineral Resources"
            ),
        )
        d["texts"].append(b)
    pages = parse_layout(d)
    assert [p.section for p in pages] == [2, 3]
    assert len(rebuild(pages)) == 2


def test_binding_scope_and_page_coverage():
    from hashlib import sha256

    from extraction.pipeline import bind

    d = sample()
    digest = sha256(b"example").hexdigest()
    d["origin"] = {"binary_hash": int(digest[-16:], 16)}
    assert len(bind(d, digest, 2)) == 2
    with pytest.raises(ValueError, match="source"):
        bind(d, "a" * 64, 2)
    with pytest.raises(ValueError, match="coverage"):
        bind(d, digest, 3)


@pytest.mark.parametrize("offset,expected", [(5, 1), (80, 2)])
def test_only_aligned_jorc_headerless_pages_inherit(offset, expected):
    d = sample()
    for k, t in enumerate(d["tables"]):
        t["captions"] = []
        data = t["data"]
        data["num_cols"] = 3
        data["table_cells"] = []
        for col, h in enumerate(["Criteria", "JORC Code explanation", "Commentary"]):
            x = 20 + col * 150 + k * offset
            c = cell(1, col, "Source")
            c["bbox"] = dict(l=x, t=80, r=x + 30, b=90, coord_origin="TOPLEFT")
            data["table_cells"].append(c)
            if not k:
                data["table_cells"].append(cell(0, col, h, True))
    d["texts"][0]["text"] = "Section 3 Estimation and Reporting of Mineral Resources"
    groups = rebuild(parse_layout(d))
    assert len(groups) == expected
    if expected == 1:
        assert groups[0][1].header_source == "#/tables/0"


def test_conflicting_continuation_id_with_right_shape_stays_separate():
    d = sample()
    d["texts"][2]["text"] = "Table 2. Reserves continued"
    assert len(rebuild(parse_layout(d))) == 2


def test_stage_history_and_mismatch(tmp_path):
    from hashlib import sha256

    from extraction.pipeline import load_layout, load_ocr, store_layout, store_ocr

    d = sample()
    digest = sha256(b"example").hexdigest()
    d["origin"] = {"binary_hash": int(digest[-16:], 16)}
    store_layout(tmp_path, d, digest, 2)
    original = load_layout(tmp_path, digest, 2)
    assert original == parse_layout(d)
    store_ocr(tmp_path, digest, {1: ()})
    assert load_ocr(tmp_path, digest) == {1: ()}
    with pytest.raises(FileExistsError):
        store_layout(tmp_path, d, digest, 2)
    with pytest.raises(ValueError, match="Stale"):
        load_ocr(tmp_path, "a" * 64)
    path = tmp_path / "layout.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Stale"):
        load_layout(tmp_path, digest, 2)
    with pytest.raises(ValueError, match="Stale"):
        load_ocr(tmp_path, digest)
