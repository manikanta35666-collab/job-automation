"""Frozen Config C: training (once) and loading (every run).

English/other JDs -> TF-IDF + E5-small (tfidf_e5_lr, context_struct)
German JDs        -> E5-base (e5_lr, context_struct)
Strength          -> parser projection first, else the learned strength head of the TF-IDF + E5-small model.

Trained on the 80 training JDs of the frozen jd-units-v5 dataset. The bundle stores the fitted
vectorizers/classifiers with encoders detached; encoders are re-created from pinned revisions.
The bundle contains vocabulary derived from JD text, so it is a private CI artifact, never committed.
"""
import hashlib
import json
import time
from pathlib import Path

from experiments.ml.config import (E5_BASE_MODEL, E5_BASE_REVISION, E5_MODEL, E5_PREFIX, E5_REVISION, FRAMEWORK_VERSION,
                                   ExperimentConfig)

BUNDLE_VERSION = "config-c-v1"
ROUTES = {"shared": ("tfidf_e5_lr", "context_struct", "small"), "de": ("e5_lr", "context_struct", "base")}
ENCODERS = {"small": (E5_MODEL, E5_REVISION, E5_PREFIX), "base": (E5_BASE_MODEL, E5_BASE_REVISION, E5_PREFIX)}
FROZEN = {"dataset_version": "jd-units-v5",
          "dataset_id": "7919b7a2fc8948d58ffcae0c38ab408f55745409dae69fb930b26a3cfb661a3a",
          "labels_sha256": "50b2f4dabecc57d4858bb053c640b4c2722fdff079858cab7ce7bdb16504cb6b"}


def make_encoder(size, cache_root, config=None, encode_fn=None):
    from experiments.ml.embeddings import MiniLMEncoder
    config = config or ExperimentConfig()
    name, rev, prefix = ENCODERS[size]
    if encode_fn is not None:  # tests only
        return MiniLMEncoder("fake", "test", Path(cache_root) / "embeddings", encode_fn=encode_fn, prefix=size)
    return MiniLMEncoder(name, rev, Path(cache_root) / "embeddings", config.embed_batch_size, config.seed, prefix=prefix)


def attach(clf, encoder):
    clf.encoder = encoder
    for head in (clf.semantic, clf.strength):
        if head is None:
            continue
        for obj in vars(head).values():
            if hasattr(obj, "encoder"):
                obj.encoder = encoder
    return clf


def train(data, out, cache_root, encode_fn=None):
    """data: final_compare.load() output (frozen v5, split checks done). Writes the bundle."""
    import joblib
    import sklearn
    from experiments.ml.final_compare import CLASSES
    from experiments.ml.models import UnitClassifier
    if data["freeze"]["dataset_id"] != FROZEN["dataset_id"] or data["freeze"]["labels_sha256"] != FROZEN["labels_sha256"]:
        raise ValueError("Training data is not the frozen jd-units-v5")
    config = ExperimentConfig(abstain_threshold=0.0)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    train_ex = [e for e in data["examples"] if e.job_id in data["train"] and e.label in CLASSES]
    files, timing = {}, {}
    for route, (model, variant, size) in ROUTES.items():
        t0 = time.perf_counter()
        enc = make_encoder(size, cache_root, config, encode_fn)
        clf = UnitClassifier(model, variant, config, enc).fit(train_ex)
        clf.detach_encoder()
        path = out / f"{route}.joblib"
        joblib.dump(clf, path)
        files[route] = {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "model": model, "variant": variant, "encoder": dict(zip(("name", "revision", "prefix"), ENCODERS[size]))}
        timing[route] = round(time.perf_counter() - t0, 1)
    manifest = {"bundle_version": BUNDLE_VERSION, "framework": FRAMEWORK_VERSION, **FROZEN,
                "annotation_provenance": "ai_assisted_draft", "human_verified": False,
                "training_jds": sorted(data["train"]), "training_units": len(train_ex), "classes": list(CLASSES),
                "routing": {"de": "de", "en": "shared", "mixed": "shared", "unknown": "shared"},
                "strength": "parser projection, else learned strength head of the shared model",
                "hyperparameters": {"lr_c": config.lr_c, "tfidf_max_features": config.tfidf_max_features,
                                    "min_class_train_examples": config.min_class_train_examples, "seed": config.seed,
                                    "abstain_threshold": 0.0},
                "excluded": {"hier_tfidf_lr": "not part of Config C; its threshold bug is fixed in models.py but it is not used"},
                "files": files, "train_seconds": timing, "sklearn": sklearn.__version__,
                "fake_encoder": encode_fn is not None}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load(model_dir, cache_root, encode_fn=None):
    """Load the bundle and attach pinned encoders. Verifies file hashes and the frozen dataset."""
    import joblib
    model_dir = Path(model_dir)
    manifest = json.loads((model_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest["bundle_version"] != BUNDLE_VERSION or manifest["dataset_id"] != FROZEN["dataset_id"]:
        raise ValueError("Model bundle is not the frozen Config C")
    if manifest.get("fake_encoder") and encode_fn is None:
        raise ValueError("Bundle was trained with a fake encoder (tests only)")
    models = {}
    for route, meta in manifest["files"].items():
        path = model_dir / meta["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"]:
            raise ValueError(f"Model file hash mismatch: {path.name}")
        size = ROUTES[route][2]
        models[route] = attach(joblib.load(path), make_encoder(size, cache_root, encode_fn=encode_fn))
    return manifest, models
