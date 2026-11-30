"""Week 8 — RAG pipeline: load documents, chunk, embed, retrieve, generate.

Follows the handbook's four steps (chunk -> index -> retrieve -> generate) with
three changes that matter for these particular documents:

  1. Structure-aware chunking instead of fixed 600-char windows. The Trestle doc
     is a table of ~700 field definitions and the schema reference is a table of
     columns; cutting them every 600 characters splits a field's name from its
     definition. We split on markdown sections, then pack whole lines/paragraphs
     up to CHUNK_CHARS, and prefix every chunk with "[Document > Section]" so the
     embedding knows where it came from.
  2. Hybrid retrieval: Gemini embedding similarity + BM25 keyword scoring, merged
     with reciprocal rank fusion. Embeddings are bad at exact identifiers like
     "california_sold", "CDOM" or "LM_Int2_3"; BM25 is good at them.
  3. Light query expansion for synonyms the sources use differently — e.g. the
     Primer calls it the "sale-to-list ratio" while Week 5 calls it
     "list-to-close".

Embeddings and the Gemini REST client come from ../semantic-search/scripts/embeddings.py.

Index files (gitignored under idx/data/):
    idx/data/rag/vectors.npy     float32 [N, dims], L2-normalised
    idx/data/rag/chunks.json     {"model", "dims", "builtAt", "sources": {...}, "chunks": [...]}
    idx/data/rag/sources/        generated docs (Week 5 market summaries, live schema)
"""
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_DIR = SKILL_DIR.parent
PROJECT_ROOT = SKILLS_DIR.parent
STATIC_SOURCES_DIR = SKILL_DIR / "sources"

# IDX_RAG_DIR lets the tests use a throwaway folder instead of the real index.
RAG_DIR = Path(os.environ.get("IDX_RAG_DIR") or PROJECT_ROOT / "data" / "rag")
GENERATED_SOURCES_DIR = RAG_DIR / "sources"
EXTRA_SOURCES_DIR = RAG_DIR / "extra"          # drop your own .md/.txt docs here
VECTORS_PATH = RAG_DIR / "vectors.npy"
CHUNKS_PATH = RAG_DIR / "chunks.json"

sys.path.insert(0, str(SKILLS_DIR / "semantic-search" / "scripts"))
from embeddings import (EmbeddingError, _config, _post, API_BASE,  # noqa: E402
                        current_model_info, embed_query, embed_texts, text_hash)

CHUNK_CHARS = 1100     # target chunk size (whole lines are never split)
OVERLAP_LINES = 1      # repeat the last line of a chunk at the start of the next one
TOP_K = 5
RRF_K = 60

# Friendly titles shown to the user as citations.
SOURCE_TITLES = {
    "real_estate_primer.md": "Real Estate Data Analyst Primer",
    "trestle_reso_fields.md": "Trestle Property Metadata (RESO field definitions)",
    "schema_reference.md": "IDX Handbook — Data Schema Reference",
    "market_summaries.md": "Week 5 Market Summaries (california_sold)",
    "live_schema.md": "Live MySQL schema (SHOW COLUMNS)",
}

# Query expansion: if the query mentions a key, the values are appended for BM25
# and for the embedding. Keep these to genuine synonyms used across the sources.
SYNONYMS = {
    "list-to-close": ["sale-to-list ratio", "ClosePrice to ListPrice ratio", "close-to-list"],
    "list to close": ["sale-to-list ratio", "ClosePrice to ListPrice ratio"],
    "sale-to-list": ["list-to-close", "ClosePrice to ListPrice ratio"],
    "close-to-list": ["sale-to-list ratio", "list-to-close"],
    "dom": ["days on market", "DaysOnMarket"],
    "cdom": ["cumulative days on market", "CumulativeDaysOnMarket"],
    "hoa": ["association fee", "Home Owners Association"],
    "apn": ["parcel number", "ParcelNumber"],
    "comps": ["comparable sales", "sold comps"],
    "sqft": ["square feet", "LivingArea"],
    "zip": ["postal code", "PostalCode"],
}


class RagError(RuntimeError):
    pass


# ---------------------------------------------------------------- documents

def _title_for(path: Path) -> str:
    return SOURCE_TITLES.get(path.name) or path.stem.replace("_", " ").replace("-", " ").title()


def source_files() -> list[Path]:
    files = sorted(STATIC_SOURCES_DIR.glob("*.md"))
    for d in (GENERATED_SOURCES_DIR, EXTRA_SOURCES_DIR):
        if d.exists():
            files += sorted(p for p in d.iterdir() if p.suffix.lower() in (".md", ".txt"))
    return files


def load_documents() -> list[dict]:
    docs = []
    for p in source_files():
        text = p.read_text(encoding="utf-8").strip()
        if text:
            docs.append({"title": _title_for(p), "file": p.name, "content": text})
    return docs


# ---------------------------------------------------------------- chunking

def _sections(text: str) -> list[tuple[str, list[str]]]:
    """Split markdown into (section heading, lines). Text before the first '## ' is 'Overview'."""
    sections, heading, lines = [], "Overview", []
    for line in text.splitlines():
        if line.startswith("# ") and not sections and not lines:
            continue  # document title; the title is added to every chunk anyway
        if line.startswith("## "):
            if any(l.strip() for l in lines):
                sections.append((heading, lines))
            heading, lines = line[3:].strip(), []
        else:
            lines.append(line)
    if any(l.strip() for l in lines):
        sections.append((heading, lines))
    return sections


def _units(lines: list[str]) -> list[str]:
    """Group lines into indivisible units: a list item / table row is one unit,
    a prose paragraph (lines until a blank) is one unit."""
    units, para = [], []

    def flush():
        if para:
            units.append(" ".join(s.strip() for s in para))
            para.clear()

    for line in lines:
        s = line.rstrip()
        if not s.strip():
            flush()
        elif re.match(r"^\s*([-*•]|\d+\.)\s", s):
            flush()
            units.append(s.strip())
        else:
            para.append(s)
    flush()
    return units


def chunk_document(doc: dict, chunk_chars: int = CHUNK_CHARS) -> list[dict]:
    chunks = []
    for heading, lines in _sections(doc["content"]):
        units = _units(lines)
        prefix = f"[{doc['title']} > {heading}]\n"
        cur: list[str] = []
        size = 0
        for u in units:
            # a single oversized unit gets hard-split (rare: very long paragraphs)
            pieces = [u[i:i + chunk_chars] for i in range(0, len(u), chunk_chars)] or [u]
            for piece in pieces:
                if cur and size + len(piece) > chunk_chars:
                    chunks.append((heading, cur))
                    cur = cur[-OVERLAP_LINES:] if OVERLAP_LINES else []
                    size = sum(len(c) for c in cur)
                cur.append(piece)
                size += len(piece) + 1
        if cur:
            chunks.append((heading, cur))
    out = []
    seen = set()
    for heading, body in chunks:
        text = f"[{doc['title']} > {heading}]\n" + "\n".join(body)
        if text in seen:
            continue
        seen.add(text)
        out.append({"source": doc["title"], "file": doc["file"], "section": heading,
                    "text": text, "hash": text_hash(text)})
    return out


def chunk_all(docs: list[dict]) -> list[dict]:
    chunks = []
    for d in docs:
        chunks.extend(chunk_document(d))
    for i, c in enumerate(chunks):
        c["id"] = i
    return chunks


# ---------------------------------------------------------------- BM25

_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = set("a an and are as at be by can do does for from has have how i in is it its of on or "
            "the this to was what when where which who why with you your me my mean means".split())


def tokenize(text: str) -> list[str]:
    text = text.lower().replace("-", " ")
    toks = []
    for t in _TOKEN.findall(text):
        if t in _STOP:
            continue
        toks.append(t)
        if "_" in t:                       # california_sold -> also california, sold
            toks.extend(p for p in t.split("_") if p and p not in _STOP)
    return toks


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(d)) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: str) -> np.ndarray:
        q = tokenize(query)
        out = np.zeros(len(self.tfs), dtype=np.float32)
        for i, tf in enumerate(self.tfs):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (
                        f + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1)))
            out[i] = s
        return out


# ---------------------------------------------------------------- index store

def load_index() -> tuple[np.ndarray, dict]:
    if not (VECTORS_PATH.exists() and CHUNKS_PATH.exists()):
        raise RagError("RAG index not built yet. Run build_rag_index.py first.")
    meta = json.loads(CHUNKS_PATH.read_text(encoding="utf-8"))
    vectors = np.load(VECTORS_PATH)
    if vectors.shape[0] != len(meta["chunks"]):
        raise RagError("RAG index files are out of sync — rebuild with build_rag_index.py --rebuild.")
    info = current_model_info()
    if meta.get("model") != info["model"] or meta.get("dims") != info["dims"]:
        raise RagError(f"Index was built with {meta.get('model')}/{meta.get('dims')} but the current "
                       f"config is {info['model']}/{info['dims']}. Rebuild with --rebuild.")
    return vectors, meta


def save_index(vectors: np.ndarray, meta: dict) -> None:
    RAG_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_vec = tempfile.mkstemp(dir=RAG_DIR, suffix=".npy")
    os.close(fd)
    np.save(tmp_vec, vectors.astype(np.float32))
    fd, tmp_meta = tempfile.mkstemp(dir=RAG_DIR, suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    os.replace(tmp_vec, VECTORS_PATH)
    os.replace(tmp_meta, CHUNKS_PATH)


def build_index(chunks: list[dict], rebuild: bool = False, batch: int = 100, log=print) -> dict:
    """Embed chunks, reusing vectors for chunks whose text hasn't changed."""
    info = current_model_info()
    old = {}
    if not rebuild and VECTORS_PATH.exists() and CHUNKS_PATH.exists():
        try:
            vecs, meta = load_index()
            old = {c["hash"]: vecs[i] for i, c in enumerate(meta["chunks"])}
        except RagError:
            old = {}
    todo = [c for c in chunks if c["hash"] not in old]
    log(f"{len(chunks)} chunks; {len(chunks) - len(todo)} unchanged, {len(todo)} to embed.")
    new = {}
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        vecs = embed_texts([c["text"] for c in part], task="RETRIEVAL_DOCUMENT")
        for c, v in zip(part, vecs):
            new[c["hash"]] = v
        log(f"  embedded {min(i + batch, len(todo))}/{len(todo)}")
    vectors = np.stack([new.get(c["hash"], old.get(c["hash"])) for c in chunks]) if chunks \
        else np.zeros((0, info["dims"]), dtype=np.float32)
    by_source = Counter(c["source"] for c in chunks)
    meta = {"model": info["model"], "dims": info["dims"],
            "builtAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sources": dict(by_source), "chunks": chunks}
    save_index(vectors, meta)
    return {"chunks": len(chunks), "embedded": len(todo), "sources": dict(by_source)}


# ---------------------------------------------------------------- retrieval

def expand_query(query: str) -> str:
    q = query.lower()
    extra = []
    for key, alts in SYNONYMS.items():
        if re.search(rf"(?<![a-z0-9_]){re.escape(key)}(?![a-z0-9_])", q):
            extra.extend(alts)
    return query + (" (" + "; ".join(dict.fromkeys(extra)) + ")" if extra else "")


def retrieve(query: str, vectors: np.ndarray, meta: dict, top_k: int = TOP_K,
             bm25: "BM25 | None" = None) -> list[dict]:
    """Hybrid retrieval with reciprocal rank fusion of vector and BM25 rankings."""
    chunks = meta["chunks"]
    if not chunks:
        return []
    expanded = expand_query(query)
    q_vec = embed_query(expanded)
    sims = vectors @ q_vec                                   # rows are unit vectors -> cosine
    bm25 = bm25 or BM25([c["text"] for c in chunks])
    kw = bm25.scores(expanded)

    pool = 50
    vec_rank = np.argsort(-sims)[:pool]
    kw_rank = [i for i in np.argsort(-kw)[:pool] if kw[i] > 0]
    fused: dict[int, float] = {}
    for r, i in enumerate(vec_rank):
        fused[int(i)] = fused.get(int(i), 0.0) + 1.0 / (RRF_K + r + 1)
    for r, i in enumerate(kw_rank):
        fused[int(i)] = fused.get(int(i), 0.0) + 1.0 / (RRF_K + r + 1)
    best = sorted(fused, key=lambda i: fused[i], reverse=True)[:top_k]
    return [{**chunks[i], "similarity": round(float(sims[i]), 4),
             "keywordScore": round(float(kw[i]), 3), "fusedScore": round(fused[i], 5)}
            for i in best]


# ---------------------------------------------------------------- generation

SYSTEM_PROMPT = (
    "You are the IDX Exchange real estate knowledge assistant. Answer ONLY from the numbered "
    "context passages. Cite passages inline like [1] or [2][3]. If the passages do not contain "
    "the answer, reply exactly: I don't have that in my reference documents. "
    "Do not use outside knowledge, do not guess numbers, and keep the answer short enough for a "
    "WhatsApp message (a few sentences or a short list). If sources use different names for the "
    "same idea (e.g. sale-to-list vs list-to-close ratio), say so. When listing table columns, "
    "list every column that appears in the passages for that table."
)


def build_prompt(query: str, passages: list[dict]) -> str:
    ctx = "\n\n".join(f"[{i}] (source: {p['source']} — {p['section']})\n{p['text']}"
                      for i, p in enumerate(passages, 1))
    return f"Context passages:\n\n{ctx}\n\nQuestion: {query}\n\nAnswer with citations:"


def generate(query: str, passages: list[dict]) -> str:
    cfg = _config()
    if os.environ.get("IDX_FAKE_LLM") == "1":       # tests only
        return f"FAKE ANSWER to '{query}' using [1]"
    if not cfg["api_key"]:
        raise EmbeddingError("No GEMINI_API_KEY found (set it in idx/.env).")
    model = os.environ.get("GEMINI_CHAT_MODEL") or _env_file_value("GEMINI_CHAT_MODEL") or "gemini-3.8-flash"
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": build_prompt(query, passages)}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4096},
    }
    data = _post(f"{API_BASE}/models/{model}:generateContent", body, cfg["api_key"])
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") or \
            ((data.get("candidates") or [{}])[0].get("finishReason"))
        raise EmbeddingError(f"Gemini returned no text (reason: {reason})") from None
    if not text:
        raise EmbeddingError("Gemini returned an empty answer")
    return text


def _env_file_value(key: str):
    try:
        from db import load_env
        return load_env().get(key)
    except Exception:
        return None
