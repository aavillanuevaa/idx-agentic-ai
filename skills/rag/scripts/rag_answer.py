#!/usr/bin/env python3
"""Week 8 — answer a real estate / MLS / data-dictionary question from indexed documents.

Usage (venv python):
    rag_answer.py "What does DOM mean?"
    rag_answer.py "What columns are in california_sold?" --top 6
    rag_answer.py "What is a list-to-close ratio?" --retrieve-only   # passages only, no LLM call

Prints JSON:
    mode       "answer"         -> `answer` is grounded in `sources`
               "retrieval_only" -> generation skipped/failed; answer from `passages` yourself
               "error"          -> index missing or embedding failed (see `error`)
    answer     Gemini's answer with [n] citations (mode "answer" only)
    sources    [{n, source, section, similarity}] — what each [n] refers to
    passages   the retrieved text (only with --retrieve-only or on fallback)
"""
import argparse
import json

import rag_core as rc


def run(question: str, top_k: int = rc.TOP_K, retrieve_only: bool = False) -> dict:
    try:
        vectors, meta = rc.load_index()
        passages = rc.retrieve(question, vectors, meta, top_k=top_k)
    except (rc.RagError, rc.EmbeddingError) as e:
        return {"mode": "error", "question": question, "error": str(e)}

    sources = [{"n": i, "source": p["source"], "section": p["section"],
                "similarity": p["similarity"]} for i, p in enumerate(passages, 1)]
    out = {"question": question, "sources": sources}
    if retrieve_only:
        out.update(mode="retrieval_only",
                   passages=[{"n": i, "text": p["text"]} for i, p in enumerate(passages, 1)])
        return out
    try:
        out.update(mode="answer", answer=rc.generate(question, passages))
    except rc.EmbeddingError as e:
        out.update(mode="retrieval_only", generationError=str(e),
                   passages=[{"n": i, "text": p["text"]} for i, p in enumerate(passages, 1)])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--top", type=int, default=rc.TOP_K)
    ap.add_argument("--retrieve-only", action="store_true")
    args = ap.parse_args()
    print(json.dumps(run(args.question, max(1, min(args.top, 10)), args.retrieve_only)))


if __name__ == "__main__":
    main()
