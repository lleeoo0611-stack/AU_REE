from uuid import UUID

import httpx
import pytest

from ingestion.gemis import ENDPOINT, discover
from ingestion.national_roster import load_roster


def page():
    hits = []
    for i, name in enumerate(
        ["Nolans Bore rare earths report", "Nolans Bore Lithium Project", "REE survey near Darwin"]
    ):
        record = dict(
            id=str(UUID(int=i + 1)),
            type="item",
            name=name,
            inArchive=True,
            withdrawn=False,
            discoverable=True,
            metadata={"dc.date.issued": [dict(value="2010")]},
        )
        hits.append({"_embedded": {"indexableObject": record}})
    return {
        "_embedded": {
            "searchResult": {
                "page": dict(number=0, totalPages=1, totalElements=3, size=100),
                "_embedded": {"objects": hits},
            }
        }
    }


def run(tmp_path, body):
    roster = load_roster()
    p = next(p for p in roster.projects if p.name == "Nolans")

    def fetch(req):
        assert str(req.url).split("?")[0] == ENDPOINT
        assert req.url.params["query"] == '"Nolans Bore"'
        return httpx.Response(200, json=body)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        return discover(tmp_path, roster, p.project_id, "Nolans Bore", client=client)


def test_catalogue_leads_are_not_issuer_releases(tmp_path):
    rows, index = run(tmp_path, page())
    assert [r.reason for r in rows] == ["REE_TITLE_LEAD", "NO_REE_IN_TITLE", "NO_PROJECT_IN_TITLE"]
    assert rows[0].issued == "2010"
    args = (tmp_path, load_roster(), index.project_id, index.term)
    assert discover(*args, pins=index) == (rows, index)
    (tmp_path / index.pages[0]).write_bytes(b"{}")
    with pytest.raises(ValueError):
        discover(*args, pins=index)


@pytest.mark.parametrize("fault", ["duplicate", "missing", "withdrawn", "shifted"])
def test_public_complete_pages_only(tmp_path, fault):
    data = page()
    part = data["_embedded"]["searchResult"]
    objs = part["_embedded"]["objects"]
    if fault == "duplicate":
        objs[0] = objs[1]
    if fault == "missing":
        objs.pop()
    if fault == "withdrawn":
        objs[0]["_embedded"]["indexableObject"]["withdrawn"] = True
    if fault == "shifted":
        part["page"]["number"] = 2
    with pytest.raises(ValueError):
        run(tmp_path, data)


def test_only_rostered_nt_names_and_no_reserved_projects(tmp_path):
    roster = load_roster()
    for p in roster.projects:
        term = (
            "Unrelated project"
            if p.project_id not in roster.reserved and p.state == "NT"
            else p.name
        )
        with pytest.raises(ValueError, match="eligible"):
            discover(tmp_path, roster, p.project_id, term)
