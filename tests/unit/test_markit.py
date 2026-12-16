"""No sockets, credentials, PDFs or browser installations required."""

import hashlib
from types import SimpleNamespace

import httpx
import pytest

from ingestion.markit import API, AccessError, collect, fetch_listing, parse_listing


def listing():
    return {
        "data": {
            "symbol": "TEST",
            "items": [
                {
                    "date": "2024-09-02T01:00:00Z",
                    "headline": "JORC Mineral Resource",
                    "documentKey": "2924-12345678-2A12345",
                    "url": "https://invalid.example",
                },
                {
                    "date": "2024-09-01T01:00:00Z",
                    "headline": "Other",
                    "documentKey": "2924-999-2A999",
                },
            ],
        }
    }


def test_stream_key_filter_dedup_and_pause(tmp_path):
    calls = []
    waits = []
    body = b"%PDF-1.7\nsynthetic\n%%EOF\n"

    def respond(request):
        calls.append(request.url.path)
        if "announcements" in request.url.path:
            return httpx.Response(200, json=listing())
        return httpx.Response(200, content=body, headers={"content-type": "application/pdf"})

    for _ in range(2):
        results = collect(
            ["TEST"],
            tmp_path,
            authorized=True,
            transport=httpx.MockTransport(respond),
            pause=waits.append,
        )
        assert results[0]["sha256"] == hashlib.sha256(body).hexdigest()
    assert len(list(tmp_path.glob("*.pdf"))) == 1
    assert calls.count("/asx-research/1.0/file/2924-12345678-2A12345") == 1
    assert all(2 <= wait <= 5 for wait in waits) and len(waits) == 2


def test_permissions(tmp_path):
    with pytest.raises(AccessError):
        collect(
            ["TEST"],
            tmp_path,
            authorized=False,
            transport=httpx.MockTransport(lambda req: pytest.fail("network")),
        )


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (403, b"denied"),
        (429, b"wait"),
        (200, b"<html>agree</html>"),
        (200, b"%PDF-truncated"),
        (302, b""),
    ],
)
def test_blocked_or_invalid_files_are_not_saved(tmp_path, code, body):
    def respond(request):
        if "announcements" in request.url.path:
            return httpx.Response(200, json=listing())
        return httpx.Response(
            code,
            content=body,
            headers={"content-type": "application/pdf", "location": "https://example.org/"},
        )

    waits = []
    result = collect(
        ["TEST"],
        tmp_path,
        authorized=True,
        transport=httpx.MockTransport(respond),
        pause=waits.append,
    )
    assert result[0]["status"] == "REVIEW_REQUIRED"
    assert not list(tmp_path.iterdir())
    assert len(waits) == 1


@pytest.mark.parametrize("key", ["../bad", "", None, "https://other.example", "key?q=1"])
def test_invalid_key(key):
    data = listing()
    data["data"]["items"][0]["documentKey"] = key
    with pytest.raises(ValueError):
        parse_listing("TEST", data)


def test_session_is_fresh_host_scoped_and_never_logs_cookies(monkeypatch):
    import json

    session = SimpleNamespace(
        url=API + "/companies/TEST/announcements?count=20&market_sensitive=false",
        status=200,
        body=json.dumps(listing()).encode(),
        cookies=(
            {
                "name": "pref",
                "value": "ok",
                "domain": "asx.api.markitdigital.com",
                "path": "/",
                "expires": -1,
            },
            {"name": "other", "value": "x", "domain": "elsewhere.invalid", "path": "/"},
            {
                "name": "expired",
                "value": "y",
                "domain": "asx.api.markitdigital.com",
                "path": "/",
                "expires": 1,
            },
        ),
    )
    monkeypatch.setattr("ingestion.markit._browser_listing", lambda url: session)
    with httpx.Client() as client:
        assert len(fetch_listing(client, "TEST", browser=True)) == 2
        assert client.build_request("GET", API + "/file/test").headers["cookie"] == "pref=ok"
        assert "cookie" not in client.build_request("GET", "https://example.com/").headers
        assert (
            "cookie" not in client.build_request("GET", "http://asx.api.markitdigital.com/").headers
        )


def test_one_random_pause_per_issuer_and_listing_only(tmp_path):
    def respond(request):
        assert request.url.path.endswith("announcements")
        data = listing()
        data["data"]["symbol"] = request.url.path.split("/")[-2]
        return httpx.Response(200, json=data)

    waits = []
    result = collect(
        ["AAA", "BBB"],
        tmp_path,
        authorized=True,
        listing_only=True,
        transport=httpx.MockTransport(respond),
        pause=waits.append,
    )
    assert len(waits) == 2
    assert len(result) == 4 and all(r["status"] == "LISTED" for r in result)
    assert not list(tmp_path.iterdir())


def test_no_browser_retry_on_consent_or_http_failure(tmp_path, monkeypatch):
    monkeypatch.setattr("ingestion.markit._browser_listing", lambda url: pytest.fail("retry"))
    result = collect(
        ["TEST"],
        tmp_path,
        authorized=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(403)),
        pause=lambda seconds: None,
    )
    assert result[0]["reason"] == "403"
