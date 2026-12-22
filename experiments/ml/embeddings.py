"""Frozen MiniLM sentence embeddings with a versioned on-disk cache.

The encoder is pretrained and never fitted on our data, so computing embeddings
for all units up front does not leak validation labels into training.

Reproducibility: the model is downloaded at an exact Hugging Face commit and the
resolved snapshot directory is checked against it; PyTorch must be a CPU-only
build. The cache key includes model, revision, embedding settings and the
torch / sentence-transformers versions, so any change gets a fresh cache.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

import numpy as np

CACHE_SCHEMA = "emb-cache-v2"
COMMIT = re.compile(r"[0-9a-f]{40}")


def library_versions():
    from importlib import metadata
    out = {}
    for name in ("torch", "sentence-transformers", "transformers"):
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = None
    return out


def verify_cpu_torch():
    """Require a CPU-only PyTorch build; returns version facts for the report."""
    import torch
    cuda = torch.version.cuda
    if cuda is not None or torch.cuda.is_available():
        raise RuntimeError(f"PyTorch {torch.__version__} is a CUDA build (cuda={cuda}); install the CPU wheel "
                           "with --extra-index-url https://download.pytorch.org/whl/cpu")
    return {"torch": torch.__version__, "cuda": cuda, "cpu_only": True}


class EmbeddingCache:
    def __init__(self, root, identity):
        self.identity = identity
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
        self.dir = Path(root) / f"{CACHE_SCHEMA}-{key}"
        self.dir.mkdir(parents=True, exist_ok=True)
        meta = self.dir / "meta.json"
        if meta.exists():
            if json.loads(meta.read_text(encoding="utf-8")) != identity:
                raise RuntimeError(f"Embedding cache identity mismatch in {self.dir}")
        else:
            meta.write_text(json.dumps(identity, indent=2, sort_keys=True), encoding="utf-8")

    @staticmethod
    def text_key(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def path(self, text):
        k = self.text_key(text)
        return self.dir / k[:2] / f"{k}.npy"

    def get(self, text):
        p = self.path(text)
        return np.load(p) if p.exists() else None

    def put(self, text, vector):
        p = self.path(text)
        p.parent.mkdir(exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        with open(tmp, "wb") as f:
            np.save(f, vector.astype(np.float32))
        os.replace(tmp, p)


# Process-wide registry of loaded SentenceTransformer models (read-only inference; thread-unsafe use is not expected).
_SHARED_MODELS = {}


class MiniLMEncoder:
    """Lazy wrapper; imports torch/sentence-transformers only when MiniLM is used.

    encode_fn injects a deterministic fake encoder for tests; it bypasses model
    download, revision and CPU checks, and its cache identity says so.
    """

    def __init__(self, model_name, revision, cache_root, batch_size=64, seed=0, encode_fn=None, allow_unpinned=False,
                 prefix=""):
        if encode_fn is None and not COMMIT.fullmatch(revision or "") and not allow_unpinned:
            raise ValueError(f"MiniLM revision must be a 40-character commit hash, got {revision!r}")
        self.model_name, self.revision, self.batch_size, self.seed = model_name, revision, batch_size, seed
        self.prefix = prefix  # e.g. "query: " for E5 models
        self._encode_fn = encode_fn
        self._model = None
        self.facts = {"model": model_name, "revision": revision, "fake_encoder": encode_fn is not None}
        if encode_fn is None:
            self.facts.update(verify_cpu_torch())
        identity = {"schema": CACHE_SCHEMA, "model": model_name, "revision": revision, "normalize": True, "prefix": prefix,
                    "fake_encoder": encode_fn is not None,
                    "libraries": {} if encode_fn is not None else library_versions()}
        self.cache = EmbeddingCache(cache_root, identity)
        self.facts["cache_dir"] = str(self.cache.dir)
        self.stats = {"cache_hits": 0, "encoded": 0, "load_seconds": 0.0, "encode_seconds": 0.0}

    def _load(self):
        if self._encode_fn is not None or self._model is not None:
            return
        shared = _SHARED_MODELS.get((self.model_name, self.revision))
        if shared is not None:  # one loaded model per pinned (model, revision) per process; prefixes/caches stay per encoder
            self._model, self.facts["resolved_snapshot"] = shared
            self.facts["shared_model"] = True
            return
        t = time.perf_counter()
        import torch
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer
        torch.manual_seed(self.seed)
        # Skip ONNX/OpenVINO/TF copies and duplicate PyTorch weights; safetensors + tokenizer suffice.
        path = Path(snapshot_download(self.model_name, revision=self.revision,
                                      ignore_patterns=["onnx/*", "openvino/*", ".eval_results/*", "*.bin", "*.h5",
                                                       "*.msgpack", "*.ot", "tf_model*", "flax_model*", "rust_model*"]))
        if COMMIT.fullmatch(self.revision) and path.name != self.revision:
            raise RuntimeError(f"Resolved snapshot {path.name} does not match pinned revision {self.revision}")
        self.facts["resolved_snapshot"] = path.name
        self._model = SentenceTransformer(str(path), device="cpu")
        _SHARED_MODELS[(self.model_name, self.revision)] = (self._model, path.name)
        self.stats["load_seconds"] += time.perf_counter() - t

    def _encode(self, texts):
        if self._encode_fn is not None:
            return np.asarray(self._encode_fn([self.prefix + t for t in texts]), dtype=np.float32)
        texts = [self.prefix + t for t in texts]
        return self._model.encode(texts, batch_size=self.batch_size, convert_to_numpy=True,
                                  normalize_embeddings=True, show_progress_bar=False)

    def encode(self, texts):
        # Empty strings (e.g. no heading) map to a zero vector without calling the model.
        result = [None] * len(texts)
        todo = {}
        for i, t in enumerate(texts):
            if not t.strip():
                continue
            v = self.cache.get(t)
            if v is not None:
                result[i] = v
                self.stats["cache_hits"] += 1
            else:
                todo.setdefault(t, []).append(i)
        if todo:
            self._load()
            t0 = time.perf_counter()
            unique = list(todo)
            vectors = self._encode(unique)
            self.stats["encode_seconds"] += time.perf_counter() - t0
            self.stats["encoded"] += len(unique)
            for text, vec in zip(unique, vectors):
                self.cache.put(text, vec)
                for i in todo[text]:
                    result[i] = vec
        dim = next((len(v) for v in result if v is not None), None)
        if dim is None:
            self._load()
            dim = len(self._encode(["x"])[0])
        return np.vstack([v if v is not None else np.zeros(dim, dtype=np.float32) for v in result])
