"""Reproducibility controls and resource measurements (CPU runners)."""
import os
import platform
import random
import resource
import sys
import time
from contextlib import contextmanager
from importlib import metadata

import numpy as np

PACKAGES = ("scikit-learn", "scipy", "numpy", "torch", "sentence-transformers", "transformers", "joblib")


def set_seeds(seed):
    os.environ["PYTHONHASHSEED"] = str(seed)
    random.seed(seed)
    np.random.seed(seed)
    try:
        import torch
        torch.manual_seed(seed)
        torch.use_deterministic_algorithms(True, warn_only=True)
    except ImportError:
        pass


def peak_rss_mb():
    # Linux reports KiB, macOS bytes.
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 1024 / 1024 if sys.platform == "darwin" else rss / 1024


@contextmanager
def timed(store, key):
    t = time.perf_counter()
    try:
        yield
    finally:
        store[key] = store.get(key, 0.0) + time.perf_counter() - t


def package_report():
    """Installed versions and on-disk size per package (MB), when installed."""
    out = {}
    for name in PACKAGES:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            out[name] = None
            continue
        size = 0
        for f in dist.files or []:
            try:
                size += os.path.getsize(dist.locate_file(f))
            except OSError:
                pass
        out[name] = {"version": dist.version, "size_mb": round(size / 1e6, 1)}
    return out


def environment():
    return {"python": sys.version.split()[0], "platform": platform.platform(),
            "cpu_count": os.cpu_count(), "packages": package_report()}
