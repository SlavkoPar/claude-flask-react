import os
import threading

import faiss
import httpx
import numpy as np
from huggingface_hub import set_client_factory

# Same SSL relaxation app.py applies process-wide (via ssl._create_unverified_context)
# for this environment's intercepted HTTPS, applied here too since huggingface_hub's
# downloader uses its own httpx client rather than the stdlib ssl default context.
# Only for local development: on Render (which sets RENDER=true) the network
# is not intercepted, and replacing huggingface_hub's own client there breaks
# its redirect handling ("307 Temporary Redirect" when downloading the model).
if not os.environ.get("RENDER"):
    set_client_factory(lambda: httpx.Client(follow_redirects=True, timeout=None, verify=False))

# Multilingual (50+ languages, Serbian included): a question matches text of
# the same meaning in another language. It reads the first 128 tokens of a text.
# Changing the model changes the vectors, so the index files carry its name
# (see _index_path) and are rebuilt from the database rows on the first search.
EMBEDDING_MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"
EMBEDDING_DIM = 384  # output size of this model

_model = None
_indexes = {}  # namespace -> faiss index, one per embedded table (documents, answers, ...)
_lock = threading.Lock()


# A namespace whose embedded text changed gets a new tag here, so its old
# index file is no longer read and the index is rebuilt from the database rows.
# "documents": the document's text (before: the stored JSON with its file name
# and page list, which put some documents out of reach of every question).
_INDEX_TAGS = {"documents": "text."}


def _index_path(namespace):
    tag = _INDEX_TAGS.get(namespace, "")
    return os.path.join(os.path.dirname(__file__), f"faiss_{namespace}.{tag}{EMBEDDING_MODEL_NAME}.index")


def _get_model():
    global _model
    if _model is None:
        # Imported here, not at module level: it pulls in PyTorch, which costs
        # several hundred MB and many seconds. Loading it on first use lets the
        # server start (and serve login etc.) quickly on a small instance.
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(EMBEDDING_MODEL_NAME)
    return _model


def _get_index(namespace):
    if namespace not in _indexes:
        path = _index_path(namespace)
        if os.path.exists(path):
            _indexes[namespace] = faiss.read_index(path)
        else:
            _indexes[namespace] = faiss.IndexIDMap(faiss.IndexFlatL2(EMBEDDING_DIM))
    return _indexes[namespace]


def _save_index(namespace):
    faiss.write_index(_indexes[namespace], _index_path(namespace))


def _embed(text):
    vector = _get_model().encode([text], normalize_embeddings=True)[0]
    return np.asarray(vector, dtype="float32")


def add_embedding(namespace, item_id, text):
    """Embed `text` and store/replace its vector in FAISS under `item_id`."""
    with _lock:
        index = _get_index(namespace)
        ids = np.array([item_id], dtype="int64")
        index.remove_ids(ids)  # no-op if not already present (e.g. on create)
        index.add_with_ids(_embed(text).reshape(1, -1), ids)
        _save_index(namespace)


def remove_embedding(namespace, item_id):
    with _lock:
        index = _get_index(namespace)
        index.remove_ids(np.array([item_id], dtype="int64"))
        _save_index(namespace)


def missing_ids(namespace, ids):
    """The subset of `ids` that has no vector in the namespace's index yet.
    Only reads the index, so it does not load the embedding model."""
    with _lock:
        index = _get_index(namespace)
        present = set(faiss.vector_to_array(index.id_map).tolist()) if index.ntotal else set()
    return [item_id for item_id in ids if item_id not in present]


def backfill_if_needed(namespace, rows):
    """Populate the index from existing `(id, text)` rows the first time it's
    used (mirrors the seed_* once-only pattern in db.py) — skipped once the
    namespace's index file already exists on disk."""
    if os.path.exists(_index_path(namespace)):
        return
    with _lock:
        index = _get_index(namespace)
        ids, vectors = [], []
        for item_id, text in rows:
            ids.append(item_id)
            vectors.append(_embed(text))
        if ids:
            index.add_with_ids(np.array(vectors, dtype="float32"), np.array(ids, dtype="int64"))
        _save_index(namespace)


def search(namespace, query_text, k=5, max_distance=None):
    """Return up to `k` nearest item ids for `query_text` as [{"id", "distance"}, ...],
    ordered by ascending L2 distance. If `max_distance` is given, matches farther
    than that are dropped (so an unrelated query can report zero matches)."""
    with _lock:
        index = _get_index(namespace)
        if index.ntotal == 0:
            return []
        distances, ids = index.search(_embed(query_text).reshape(1, -1), min(k, index.ntotal))
    results = [
        {"id": int(item_id), "distance": float(dist)}
        for item_id, dist in zip(ids[0], distances[0])
        if item_id != -1
    ]
    if max_distance is not None:
        results = [r for r in results if r["distance"] <= max_distance]
    return results
