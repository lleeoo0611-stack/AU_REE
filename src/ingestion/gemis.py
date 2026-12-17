"""Public NT DSpace item metadata. Never follow embedded links or infer a release date."""

import json
import re
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import Field

from schemas._base import StrictModel, Text

from .catalogue_cache import fetch_metadata, read_blob, save_blob
from .national_roster import Digest, NationalRoster, words

ENDPOINT = "https://geoscience.nt.gov.au/gemis/server/api/discover/search/objects"
SIZE = 100
MAX_PAGES = 20


class Search(StrictModel):
    project_id: UUID
    term: Text
    pages: list[Digest] = Field(min_length=1, max_length=MAX_PAGES)
    records: int = Field(ge=0)


class Lead(StrictModel):
    item_id: UUID
    title: Text
    issued: Text | None
    reason: Text
    page_sha256: Digest


def discover(
    cache: Path,
    roster: NationalRoster,
    project_id: UUID,
    term: str,
    *,
    pins: Search | None = None,
    client: httpx.Client | None = None,
) -> tuple[list[Lead], Search]:
    p = roster.index.get(project_id)
    if (
        not p
        or p.state != "NT"
        or project_id in roster.reserved
        or term not in (p.name, *p.aliases)
    ):
        raise ValueError("Expected an eligible NT project term")
    if (pins is None) == (client is None):
        raise ValueError("Choose pinned replay or live search")
    leads: dict[UUID, Lead] = {}
    pages = []
    total = None
    for number in range(MAX_PAGES):
        params = {"query": f'"{term}"', "size": str(SIZE), "page": str(number)}
        if client is not None:
            raw = fetch_metadata(client, ENDPOINT, params)
            envelope = json.dumps(
                dict(endpoint=ENDPOINT, params=params, response=raw.decode()), sort_keys=True
            ).encode()
            digest = save_blob(cache, envelope)
        else:
            if not pins or number >= len(pins.pages):
                raise ValueError("Missing GEMIS page")
            digest = pins.pages[number]
        env = json.loads(read_blob(cache, digest))
        if env["endpoint"] != ENDPOINT or env["params"] != params:
            raise ValueError("GEMIS query changed")
        response = json.loads(env["response"])["_embedded"]["searchResult"]
        window = response["page"]
        rows = response["_embedded"]["objects"]
        if total is None:
            total = window["totalElements"]
        page_count = (total + SIZE - 1) // SIZE
        if (
            not 0 <= total <= SIZE * MAX_PAGES
            or window["totalElements"] != total
            or window["number"] != number
            or window["size"] != SIZE
            or window["totalPages"] != page_count
            or len(rows) != min(SIZE, total - number * SIZE)
        ):
            raise ValueError("Invalid GEMIS page")
        for row in rows:
            item = row["_embedded"]["indexableObject"]
            key = UUID(item["id"])
            if (
                item["type"] != "item"
                or item["withdrawn"] is not False
                or item["inArchive"] is not True
                or item["discoverable"] is not True
                or key in leads
            ):
                raise ValueError("Duplicate or unavailable GEMIS item")
            title = item["name"]
            dates = item["metadata"].get("dc.date.issued", [])
            heading = " " + words(title) + " "
            reason = "NO_PROJECT_IN_TITLE"
            if f" {words(term)} " in heading:
                reason = (
                    "REE_TITLE_LEAD"
                    if re.search(r"\b(?:rare earths?|ree|treo|hree|lree)\b", heading)
                    else "NO_REE_IN_TITLE"
                )
            leads[key] = Lead(
                item_id=key,
                title=title,
                issued=dates[0]["value"] if len(dates) == 1 else None,
                reason=reason,
                page_sha256=digest,
            )
        pages.append(digest)
        if number + 1 >= page_count:
            break
    observed = Search(project_id=project_id, term=term, pages=pages, records=len(leads))
    if pins and observed != pins:
        raise ValueError("GEMIS index changed")
    return list(leads.values()), observed
