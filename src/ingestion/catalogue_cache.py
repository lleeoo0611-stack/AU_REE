"""Size-bounded requests and content-addressed metadata shared by state catalogues."""

import re
from hashlib import sha256
from pathlib import Path

import httpx

MAX_BYTES = 8 * 1024 * 1024


def read_blob(directory: Path, digest: str) -> bytes:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid digest")
    data = (directory / digest).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Catalogue digest mismatch")
    return data


def save_blob(directory: Path, data: bytes) -> str:
    digest = sha256(data).hexdigest()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / digest
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)
    read_blob(directory, digest)
    return digest


def fetch_metadata(client: httpx.Client, url: str, params: dict[str, str]) -> bytes:
    with client.stream(
        "GET",
        url,
        params=params,
        headers={"User-Agent": "AU-REE/1.0 (research metadata discovery)"},
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ValueError("Catalogue too large")
            body.extend(chunk)
    return bytes(body)
