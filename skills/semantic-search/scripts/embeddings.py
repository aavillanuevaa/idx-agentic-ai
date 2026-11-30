"""Week 6 — shared embedding code: listing text, Gemini embeddings, vector index.

The handbook uses OpenAI's text-embedding-3-small. This project uses Google
Gemini (approved alternative), called over plain REST with urllib so nothing
extra needs installing. numpy comes from the project venv.

Config (environment variable or idx/.env):
    GEMINI_API_KEY       required (GOOGLE_API_KEY also accepted)
    GEMINI_EMBED_MODEL   optional, default gemini-embedding-001
    GEMINI_EMBED_DIMS    optional, default 768

Index files (gitignore idx/data/):
    idx/data/embeddings/vectors.npy     float32 [N, dims], L2-normalised rows
    idx/data/embeddings/index.json      {"model", "dims", "ids": [...], "hashes": [...]}
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[3]
# IDX_EMBED_DIR lets the tests use a throwaway folder instead of the real index.
INDEX_DIR = Path(os.environ.get("IDX_EMBED_DIR") or PROJECT_ROOT / "data" / "embeddings")
VECTORS_PATH = INDEX_DIR / "vectors.npy"
META_PATH = INDEX_DIR / "index.json"

# Reuse the MySQL layer + .env parser from property-search.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "property-search" / "scripts"))
from db import load_env  # noqa: E402

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
MAX_TEXT_CHARS = 6000   # stays well inside the embedding model's input token limit
MAX_RETRIES = 8


class EmbeddingError(RuntimeError):
    pass


# ---------------------------------------------------------------- config

def _config() -> dict:
    try:
        file_env = load_env()
    except FileNotFoundError:
        file_env = {}

    def get(key, default=None):
        return os.environ.get(key) or file_env.get(key) or default

    return {
        "api_key": get("GEMINI_API_KEY") or get("GOOGLE_API_KEY"),
        "model": get("GEMINI_EMBED_MODEL", "gemini-embedding-001"),
        "dims": int(get("GEMINI_EMBED_DIMS", "768")),
        # Test-only: deterministic offline vectors (see _fake_embed). Never set this for real use.
        "fake": get("IDX_FAKE_EMBEDDINGS") == "1",
    }


# ---------------------------------------------------------------- listing text

def build_listing_text(row: dict) -> str:
    """Handbook build_listing_embedding(), plus style/view/pool so queries like
    'craftsman with mountain views and a pool' have something to match."""
    def num(v, fmt="{:,}"):
        try:
            return fmt.format(int(v))
        except (TypeError, ValueError):
            return "unknown"

    parts = [
        f"{row.get('L_Type_') or 'Home'} in {row.get('L_City') or 'California'}, CA.",
        f"{row.get('L_Keyword2') or '?'} beds, {row.get('LM_Dec_3') or '?'} baths.",
        f"{num(row.get('LM_Int2_3'))} sq ft. Built {row.get('YearBuilt') or 'unknown'}.",
        f"Price: ${num(row.get('L_SystemPrice'))}.",
    ]
    if row.get("ArchitecturalStyle"):
        parts.append(f"Style: {row['ArchitecturalStyle']}.")
    view = row.get("View")
    if view and view not in ("None", "NULL"):
        parts.append(f"View: {view}.")
    if str(row.get("PoolPrivateYN")) in ("1", "True", "Y"):
        parts.append("Private pool.")
    remarks = re.sub(r"\s+", " ", row.get("L_Remarks") or "").strip()
    if remarks:
        parts.append(remarks)
    return " ".join(parts)[:MAX_TEXT_CHARS]


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- embedding

def _normalise(m: np.ndarray) -> np.ndarray:
    # gemini-embedding-001 only returns unit vectors at 3072 dims, so normalise
    # ourselves; afterwards cosine similarity is just a dot product.
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


def _fake_embed(texts: list[str], dims: int) -> np.ndarray:
    """Offline stand-in for tests: hashed bag-of-words. Shares words => similar."""
    out = np.zeros((len(texts), dims), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in re.findall(r"[a-z]{3,}", t.lower()):
            out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % dims] += 1.0
    return out


def _post(url: str, body: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    delay = 5.0
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            if e.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                # Rate limited / temporary error: wait and retry with backoff.
                print(f"  [gemini] HTTP {e.code}, retry {attempt}/{MAX_RETRIES - 1} in {delay:.0f}s",
                      file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise EmbeddingError(f"Gemini HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            if attempt < MAX_RETRIES:
                print(f"  [gemini] network error ({e.reason}), retry in {delay:.0f}s", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise EmbeddingError(f"Could not reach Gemini: {e.reason}") from None
    raise EmbeddingError("Gemini request failed after retries")


def embed_texts(texts: list[str], task: str = "RETRIEVAL_DOCUMENT") -> np.ndarray:
    """Embed up to 100 texts in one batchEmbedContents call. Returns normalised float32 [n, dims].

    task: RETRIEVAL_DOCUMENT for listings, RETRIEVAL_QUERY for a user's search text.
    """
    cfg = _config()
    if cfg["fake"]:
        return _normalise(_fake_embed(texts, cfg["dims"]))
    if not cfg["api_key"]:
        raise EmbeddingError("No GEMINI_API_KEY found (set it in idx/.env).")
    model = cfg["model"]
    body = {"requests": [{
        "model": f"models/{model}",
        "content": {"parts": [{"text": t}]},
        "taskType": task,
        "outputDimensionality": cfg["dims"],
    } for t in texts]}
    data = _post(f"{API_BASE}/models/{model}:batchEmbedContents", body, cfg["api_key"])
    vectors = [e["values"] for e in data.get("embeddings", [])]
    if len(vectors) != len(texts):
        raise EmbeddingError(f"Expected {len(texts)} embeddings, got {len(vectors)}")
    return _normalise(np.array(vectors, dtype=np.float32))


def embed_query(text: str) -> np.ndarray:
    return embed_texts([text], task="RETRIEVAL_QUERY")[0]


# ---------------------------------------------------------------- index store

def load_index() -> tuple[np.ndarray, dict]:
    """Returns (vectors [N, dims], meta). Empty index if nothing built yet."""
    cfg = _config()
    if not (VECTORS_PATH.exists() and META_PATH.exists()):
        return (np.zeros((0, cfg["dims"]), dtype=np.float32),
                {"model": cfg["model"], "dims": cfg["dims"], "ids": [], "hashes": []})
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    vectors = np.load(VECTORS_PATH)
    if len(meta["ids"]) != vectors.shape[0]:
        raise EmbeddingError("Index files are out of sync — delete idx/data/embeddings and rebuild.")
    return vectors, meta


def save_index(vectors: np.ndarray, meta: dict) -> None:
    """Atomic save: write temp files, then replace, so an interrupted run can't corrupt the index."""
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_vec = tempfile.mkstemp(dir=INDEX_DIR, suffix=".npy")
    os.close(fd)
    np.save(tmp_vec, vectors.astype(np.float32))
    fd, tmp_meta = tempfile.mkstemp(dir=INDEX_DIR, suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    os.replace(tmp_vec, VECTORS_PATH)
    os.replace(tmp_meta, META_PATH)


def current_model_info() -> dict:
    cfg = _config()
    return {"model": "fake-offline" if cfg["fake"] else cfg["model"], "dims": cfg["dims"]}
