"""Search over agricultural reference documents (the "handbook").

Plain BM25 over page texts, with Turkish-aware normalisation (dotted/dotless i,
diacritics folded so "ilaclama" finds "ilaçlama") and a 5-letter prefix stem,
which is crude but works for Turkish suffixes ("zararlısı", "zararlılar").
Results carry source title, page and URL so answers can cite them.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache

from .errors import InvalidInput, Unavailable
from .settings import PROJECT_ROOT

PAGES_FILE = PROJECT_ROOT / "data" / "knowledge" / "handbook_pages.jsonl"
FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"})
STOP = {"ve", "ile", "bir", "bu", "icin", "olan", "olarak", "da", "de", "en", "cok", "gibi", "veya", "daha",
        "the", "and", "for", "nasil", "nedir", "ne", "mi", "mu", "var"}
K1, B = 1.4, 0.75


def tokens(text: str) -> list[str]:
    folded = text.replace("İ", "i").replace("I", "ı").lower().translate(FOLD)
    return [w[:5] for w in re.findall(r"[a-z0-9]+", folded) if len(w) >= 3 and w not in STOP]


@lru_cache(maxsize=1)
def _index(path: str = str(PAGES_FILE)):
    try:
        with open(path, encoding="utf-8") as fh:
            pages = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError as exc:
        raise Unavailable("Handbook pages are missing; run scripts/build_handbook.py") from exc
    docs = [Counter(tokens(p["text"])) for p in pages]
    lengths = [sum(d.values()) for d in docs]
    avg = sum(lengths) / len(lengths) if lengths else 1
    df = Counter(t for d in docs for t in d)
    n = len(docs)
    idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
    return pages, docs, lengths, avg, idf


def _snippet(text: str, query_terms: set[str], width: int = 700) -> str:
    words = text.split()
    best, best_hits = 0, -1
    for i in range(0, max(1, len(words) - 20), 10):
        hits = sum(1 for w in words[i:i + 60] if tokens(w) and tokens(w)[0] in query_terms)
        if hits > best_hits:
            best, best_hits = i, hits
    out = " ".join(words[max(0, best - 10):])
    return out[:width] + ("…" if len(out) > width else "")


def search(query: str, k: int = 3) -> dict:
    terms = tokens(query or "")
    if not terms:
        raise InvalidInput("query must contain at least one meaningful word")
    k = max(1, min(int(k), 6))
    pages, docs, lengths, avg, idf = _index()
    scored = []
    for i, d in enumerate(docs):
        s = 0.0
        for t in set(terms):
            f = d.get(t)
            if f:
                s += idf[t] * f * (K1 + 1) / (f + K1 * (1 - B + B * lengths[i] / avg))
        if s > 0:
            scored.append((s, i))
    scored.sort(reverse=True)
    qset = set(terms)
    results = [{"source": pages[i]["source"], "title": pages[i]["title"], "page": pages[i]["page"],
                "url": pages[i]["url"], "score": round(s, 2), "excerpt": _snippet(pages[i]["text"], qset)}
               for s, i in scored[:k]]
    return {"query": query, "results": results,
            "sources": sorted({p["title"] for p in pages}),
            "note": "Excerpts from reference documents. Cite title and page. Pesticide doses and waiting "
                    "periods must be checked on the product label; do not give doses."}
