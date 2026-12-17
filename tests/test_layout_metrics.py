import json
from hashlib import sha256

from evaluation.vertify_layout_recovery import ASSETS, MANIFEST, structural_counts


def test_structural_matching_one_to_one_page_line_and_exact_precision():
    a = (2, 4, "1.20", "420")
    b = (2, 4, "3", "412")
    reference = [a, b, (3, 6, "1.2", "421"), (3, 9, "5", "40")]
    proposed = [a, a, b, (3, 6, "1.20", "421"), (3, 8, "5", "40"), (3, None, "5", "40")]
    result = structural_counts(reference, proposed)
    assert result["matched"] == 2 and result["unmatched"] == 4 and result["missed"] == 2
    assert result["unanchored"] == 1 and result["pages_hit"] == 1
    assert result["reference_pages"] == 2 and result["reference"] == 4
    assert structural_counts([], proposed)["unmatched"] == 6
    assert structural_counts(reference, [])["missed"] == 4


def test_public_layout_counts_are_consistent_with_the_sealed_inputs():
    """Validate published counts offline. PDF decoding is a separate restricted replay."""
    report = json.loads(MANIFEST.with_name("layout_metrics.json").read_bytes())
    manifest = json.loads(MANIFEST.read_bytes())
    previous = json.loads(MANIFEST.with_name("table_transfer_metrics.json").read_bytes())
    assert report["manifest_sha256"] == sha256(MANIFEST.read_bytes()).hexdigest()
    assert report["assets_sha256"] == sha256(ASSETS.read_bytes()).hexdigest()
    assert report["annotations_sha256"] == manifest["annotations_sha256"]
    assert report["use"] == "RESEARCH_ONLY" and report["published"] == 0
    assert report["previous_exact_retained"] == previous["scores"]["all"]["rows_exact"] == 51
    documents = report["documents"]
    assert set(documents) == {p["issuer"] for p in manifest["projects"]}
    for item in manifest["projects"]:
        d = documents[item["issuer"]]
        assert d["pages"] == item["pages"]
        assert 0 <= d["ocr_pages"] <= d["selected"] <= d["pages"]
        assert d["matched"] + d["missed"] == d["reference"] == len(item["reference"])
        assert d["matched"] + d["unmatched"] == d["candidates"] == sum(d["readers"].values())
        assert d["verified_spans"] == d["witnesses"] * 2
        assert d["pages_hit"] == d["reference_pages"]
        if not d["reference"]:
            assert not d["candidates"]
    totals = report["totals"]
    for key, value in totals.items():
        assert value == sum(d[key] for d in documents.values())
    assert totals["pages_hit"] == 13 and totals["matched"] >= 153
    assert totals["reference"] == 161
    checks = report["validation_route"].values()
    assert all(not v["missed"] and v["reference"] == v["hit"] for v in checks)
    assert sum(v["hit"] for v in checks) == 25
