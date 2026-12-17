import pytest

from extraction.table_engines import from_html, proposals, variant_key
from extraction.table_parser import Box
from test_table_semantics import UNITS

BOX = Box(25, 10, 310, 160)
HTML = """<html><body><table><tr><td rowspan="2">Category</td><td colspan="2">Mineral Resource</td></tr>
<tr><td>Tonnes (Mt)</td><td>TREO (ppm)</td></tr><tr><td>Measured</td><td>10</td><td>500</td></tr></table></body></html>"""


def test_tablemagic_preserves_spans_and_scales_without_forcing_evidence():
    t = from_html(HTML, 2, BOX, "pp", [])
    assert t.ref == "pp" and t.cells[0].end_row == 2 and t.cells[1].end_col == 3
    assert t.headers == (
        "Category",
        "Mineral Resource | Tonnes (Mt)",
        "Mineral Resource | TREO (ppm)",
    )
    assert all(c.box is None for c in t.cells)
    [proposal] = proposals(t, ["", "Mineral Resource\nMeasured 10 500"], "a" * 64, UNITS)
    assert proposal.ore.normalized_value == 10 and proposal.treo.normalized_value == 500
    assert not proposal.publishable and proposal.cells[0].engine == "PP_TABLEMAGIC"


@pytest.mark.parametrize(
    "html",
    [
        "",
        HTML * 2,
        HTML.replace('rowspan="2"', 'rowspan="-1"'),
        HTML.replace('colspan="2"', 'colspan="999999"'),
        HTML.replace("</tr>", ""),
        HTML.replace("</td>", ""),
    ],
)
def test_malformed_spans_and_ambiguous_grids_fail_closed(html):
    with pytest.raises(ValueError):
        from_html(html, 1, BOX, "pp", [])


def test_engine_cache_key_binds_renderer_source_and_inference():
    params = dict(
        digest="b" * 64,
        page=3,
        box=BOX,
        engine="pp",
        version="3",
        renderer="pdfium",
        scale=2,
        assets="f" * 64,
    )
    key = variant_key(**params)
    for name, alt in dict(
        page=4,
        box=Box(0, 0, 30, 50),
        engine="docling",
        version="4",
        renderer="new",
        scale=3,
        assets="e" * 64,
        digest="a" * 64,
    ).items():
        assert key != variant_key(**(params | {name: alt}))


def test_variant_rejects_payload_changes_and_other_regions(tmp_path):
    import json

    from au_ree.table_compare import _hash, _read

    path = tmp_path / "alt.json"
    body = dict(html=HTML, boxes=[])
    data = dict(payload=body, key="xyz", checksum=_hash(["xyz", body]))
    path.write_text(json.dumps(data))
    assert _read(path, "xyz") == body
    with pytest.raises(ValueError, match="Corrupt"):
        _read(path, "other")
    body["html"] = "changed"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Corrupt"):
        _read(path, "xyz")


def test_shifted_header_must_not_receive_independent_credit_even_when_number_exists():
    from extraction.table_engines import compare_evidence

    text = ["", "Mineral Resource\nMeasured 10 500 30"]
    t = from_html(HTML, 2, BOX, "doc", [])
    counts = proposals(t, text, "c" * 64, UNITS, engine="DOCLING")
    pp = from_html(HTML.replace("500", "30"), 2, BOX, "pp", [])
    shifted = proposals(pp, text, "c" * 64, UNITS)
    [disputed] = compare_evidence(counts, shifted)
    assert disputed.level == "D" and "ENGINE_READING_CONFLICT" in disputed.reasons
    assert disputed.treo.raw_value == "30" and not disputed.publishable
    [unknown] = compare_evidence([], shifted)
    assert unknown.level == "C" and "UNCONFIRMED_ENGINE_READING" in unknown.reasons
    [unambiguous] = compare_evidence(counts, counts)
    assert unambiguous.level == "B" and not unambiguous.publishable
    assert all(x.level == "C" for x in compare_evidence(counts, counts * 2))
