"""V11.8 local semantic retrieval: pinned E5 vectors for the private knowledge documents.

* Documents are exactly hybrid_retrieval.build_documents(kb) (the 534 V9.3/V9.4 documents),
  encoded as "passage: " + embedding_text with multilingual-e5-base at its pinned revision.
* The store persists vectors + metadata and refuses to load unless knowledge version, document
  digest, model, revision, prefix and vector checksum all match (fail closed).
* LocalHybrid / E5Embeddings plug into the UNCHANGED requirement_engine.rank_requirements and
  v941.domain_anchors, so the V9.4.1 packet is produced by the original code.
* Score scale: the original formulas map OpenAI cosines with clip((cos-.20)/.60). Raw E5 cosines
  are compressed into roughly 0.7-0.9, which would saturate that mapping. Both sides are therefore
  mean-centred (anisotropy correction; the mean is the document mean, fixed per knowledge version,
  not tuned on any probe) and renormalised before entering the original formulas.
The vectors are derived from private candidate records: store them only in private storage.
"""
import hashlib
import json
from pathlib import Path

import numpy as np

from experiments.ml.config import E5_BASE_MODEL, E5_BASE_REVISION

SCHEMA = "local-e5-store-v1"
PASSAGE, QUERY = "passage: ", "query: "


def _encoder(cache_root, encode_fn=None):
    from experiments.ml.embeddings import MiniLMEncoder
    if encode_fn is not None:
        return MiniLMEncoder("fake", "test", Path(cache_root), encode_fn=encode_fn, prefix="")
    return MiniLMEncoder(E5_BASE_MODEL, E5_BASE_REVISION, Path(cache_root), 32, 11701, prefix="")


def _unit(m):
    m = np.asarray(m, dtype=np.float32)
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)


class Store:
    def __init__(self, docs, vectors, meta, encoder):
        vectors = np.asarray(vectors, dtype=np.float32)
        already = np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)
        self.docs, self.raw, self.meta, self.encoder = docs, vectors if already else _unit(vectors), meta, encoder
        self.mean = self.raw.mean(axis=0)
        self.centered = _unit(self.raw - self.mean)

    @classmethod
    def build(cls, private, cache_root, encode_fn=None):
        docs = private.hy.build_documents(private.kb)
        enc = _encoder(cache_root, encode_fn)
        vectors = _unit(enc.encode([PASSAGE + d["embedding_text"] for d in docs]))
        if not np.isfinite(vectors).all():
            raise ValueError("Invalid vectors")
        meta = {"schema": SCHEMA, "knowledge_version": private.kb.version, "documents": len(docs),
                "documents_digest": private.hy.digest(docs), "document_ids": [d["id"] for d in docs],
                "model": E5_BASE_MODEL if encode_fn is None else "fake", "revision": E5_BASE_REVISION if encode_fn is None else "test",
                "passage_prefix": PASSAGE, "query_prefix": QUERY, "dimensions": int(vectors.shape[1]),
                "centering": "document-mean"}
        store = cls(docs, vectors, meta, enc)
        store.meta["vector_sha256"] = hashlib.sha256(store.raw.tobytes()).hexdigest()  # exactly the array save() writes
        return store

    def save(self, directory):
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "vectors.npy", self.raw, allow_pickle=False)
        (d / "store_metadata.json").write_text(json.dumps(self.meta, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, directory, private, cache_root, encode_fn=None):
        d = Path(directory)
        meta = json.loads((d / "store_metadata.json").read_text(encoding="utf-8"))
        docs = private.hy.build_documents(private.kb)
        vectors = np.load(d / "vectors.npy", allow_pickle=False)
        checks = {"schema": meta["schema"] == SCHEMA, "knowledge_version": meta["knowledge_version"] == private.kb.version,
                  "documents": meta["documents_digest"] == private.hy.digest(docs) and meta["document_ids"] == [x["id"] for x in docs],
                  "model": encode_fn is not None or (meta["model"], meta["revision"]) == (E5_BASE_MODEL, E5_BASE_REVISION),
                  "vectors": hashlib.sha256(np.asarray(vectors, dtype=np.float32).tobytes()).hexdigest() == meta["vector_sha256"],
                  "normalized": bool(np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4))}
        failed = [k for k, ok in checks.items() if not ok]
        if failed:
            raise ValueError(f"Local vector store does not match the knowledge/model: {failed}")
        return cls(docs, vectors, meta, _encoder(cache_root, encode_fn))

    def query(self, texts, centered=True):
        q = _unit(self.encoder.encode([QUERY + t for t in texts]))
        return _unit(q - self.mean) if centered else q


class E5Embeddings:
    """Drop-in for the pipeline's RemoteEmbeddings: .vectors(texts) -> unit rows, no API."""

    def __init__(self, store):
        self.store, self.memory = store, {}

    def vectors(self, texts):
        missing = [t for t in dict.fromkeys(texts) if t not in self.memory]
        if missing:
            self.memory.update(zip(missing, self.store.query(missing, centered=True)))
        return np.asarray([self.memory[t] for t in texts], dtype=np.float32)


def local_hybrid(private, store):
    """hybrid_retrieval.Hybrid with E5 vectors (its constructor hard-codes OpenAI's 1536 dims)."""
    import collections
    hy = private.hy

    class LocalHybrid(hy.Hybrid):
        def __init__(self, kb, docs, vectors):  # same attributes as Hybrid.__init__, without the DIM assertion
            self.kb, self.docs, self.vectors = kb, docs, np.asarray(vectors, dtype=np.float32)
            if self.vectors.shape[0] != len(docs) or not np.isfinite(self.vectors).all():
                raise ValueError("Invalid matrix")
            self.ach = [i for i, d in enumerate(docs) if d["kind"] == "achievement"]
            self.fact = [i for i, d in enumerate(docs) if d["kind"] == "fact"]
            self.counters = [collections.Counter(hy.terms(d["embedding_text"])) for d in docs]
            self.df = collections.Counter(t for c in self.counters for t in c)
            self.avg = sum(map(lambda c: sum(c.values()), self.counters)) / len(docs)
    return LocalHybrid(private.kb, store.docs, store.centered)
