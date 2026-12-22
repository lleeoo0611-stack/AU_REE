"""Only official Mistral AI GGUFs. No downloads, remote fallback or implicit loading."""

import json
from hashlib import file_digest
from importlib import import_module
from pathlib import Path
from typing import Any

# Official Ministral 3 Instruct 2512, Apache 2.0. Revisions in docs/validation.md.
SMALL = {
    "Ministral-3-3B-Instruct-2512-Q4_K_M.gguf": "9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8"
}
LARGE = {
    "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf": "33e7a72cf5e6e2cfc2f2847075acc013d68bba023e35310cef86b5cf8fdca761"
}
_APPROVED = frozenset((*SMALL.items(), *LARGE.items()))


def load_local(
    folder: Path, parts: dict[str, str] | None = None, *, context: int = 16384, seed: int = 11
) -> Any:
    """Check the selected artifact before importing the optional CPU backend."""
    selected = LARGE if parts is None else parts
    if len(selected) != 1 or next(iter(selected.items())) not in _APPROVED:
        raise ValueError("Unexpected model")
    name, digest = next(iter(selected.items()))
    path = folder / name
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Model checksum mismatch")
    return import_module("llama_cpp").Llama(
        model_path=str(path),
        n_ctx=context,
        n_threads=4,
        n_threads_batch=4,
        seed=seed,
        verbose=False,
    )


def complete(
    model: Any, instructions: str, payload: str, schema: dict[str, Any], *, max_tokens: int = 320
) -> str:
    grammar = import_module("llama_cpp").LlamaGrammar.from_json_schema(
        json.dumps(schema), verbose=False
    )
    result = model.create_chat_completion(
        messages=[dict(role="system", content=instructions), dict(role="user", content=payload)],
        grammar=grammar,
        temperature=0,
        seed=11,
        max_tokens=max_tokens,
    )
    choice = result["choices"][0]
    if choice["finish_reason"] != "stop" or not choice["message"]["content"]:
        raise ValueError("INCOMPLETE_RESPONSE")
    return str(choice["message"]["content"])
