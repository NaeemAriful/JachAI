import json

import numpy as np

from database import DATA_DIR, get_connection

_model = None  # loaded once, first time it's needed


def get_model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(DATA_DIR / "models"))
    return _model


def embed(texts):
    # each text -> list of 384 numbers
    # if the model can't load, return None for each so the app still works
    try:
        vectors = list(get_model().embed(texts))
    except Exception as error:
        print(f"Embedding model not available, semantic search disabled: {error}")
        return [None] * len(texts)

    result = []
    for vector in vectors:
        result.append(vector.tolist())
    return result


# ---------- keyword search (exact words) ----------

def keyword_search(query, limit=20):
    # put every word in quotes so fts5 treats it as a plain word
    # wheelchair monitor -> "wheelchair" "monitor"
    words = []
    for w in query.split():
        w = w.replace('"', "")
        if w:
            words.append('"' + w + '"')
    if not words:
        return []
    fts_query = " ".join(words)

    connection = get_connection()
    rows = connection.execute("""
        SELECT pages.document_id, pages.page, documents.filename,
               snippet(pages_fts, 0, '[', ']', ' ... ', 12) AS snippet,
               bm25(pages_fts) AS rank
        FROM pages_fts
        JOIN pages ON pages.id = pages_fts.rowid
        JOIN documents ON documents.id = pages.document_id
        WHERE pages_fts MATCH ?
        ORDER BY rank
        LIMIT ?
    """, (fts_query, limit)).fetchall()
    connection.close()

    results = []
    for r in rows:
        results.append({
            "document_id": r["document_id"],
            "page": r["page"],
            "filename": r["filename"],
            "snippet": r["snippet"],
            "found_by": "keyword",
        })
    return results


# ---------- semantic search (by meaning) ----------

def cosine_similarity(a, b):
    # 1 = same meaning, 0 = nothing in common
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def semantic_search(query, limit=20):
    query_vector = embed([query])[0]
    if query_vector is None:
        return []

    connection = get_connection()
    rows = connection.execute("""
        SELECT pages.document_id, pages.page, pages.text, pages.embedding, documents.filename
        FROM pages JOIN documents ON documents.id = pages.document_id
        WHERE pages.embedding IS NOT NULL
    """).fetchall()
    connection.close()

    # compare with every page. ok for a few thousand pages
    results = []
    for row in rows:
        page_vector = json.loads(row["embedding"])
        score = cosine_similarity(query_vector, page_vector)
        preview = row["text"][:160].replace("\n", " ") + " ..."
        results.append({
            "document_id": row["document_id"],
            "page": row["page"],
            "filename": row["filename"],
            "snippet": preview,
            "score": round(score, 3),
            "found_by": "semantic",
        })

    results.sort(key=lambda r: r["score"], reverse=True)  # best first
    return results[:limit]


# ---------- hybrid = both ----------

def page_key(result):
    return (result["document_id"], result["page"])


def hybrid_search(query, limit=20):
    keyword_results = keyword_search(query, limit)
    semantic_results = semantic_search(query, limit)

    keyword_pages = []
    for r in keyword_results:
        keyword_pages.append(page_key(r))

    combined = []
    added = []

    # 1st: pages both searches found
    for r in semantic_results:
        if page_key(r) in keyword_pages:
            r["found_by"] = "keyword + semantic"
            combined.append(r)
            added.append(page_key(r))

    # 2nd: keyword only
    for r in keyword_results:
        if page_key(r) not in added:
            combined.append(r)
            added.append(page_key(r))

    # 3rd: semantic only
    for r in semantic_results:
        if page_key(r) not in added:
            combined.append(r)
            added.append(page_key(r))

    return combined[:limit]


def search(query, mode="hybrid", limit=20):
    if mode == "keyword":
        return keyword_search(query, limit)
    if mode == "semantic":
        return semantic_search(query, limit)
    return hybrid_search(query, limit)
