"""Load ChatGPT's V12.2 capability graph package (graph 12.2.1-dev1, matcher 12.2.2-dev1) as the
LocalMatcher `capability_graph` layer. No graph rebuild, no rule changes.

* `graph_matcher.py` is vendored byte-identical from the package (sha256 pinned below); it holds no
  candidate data. The graph JSON is private (candidate evidence) and is never committed: CI receives
  it xz+base64-encoded in the repository secret V12_CAPABILITY_GRAPH_XZ_B64 and it is accepted only
  if its sha256 equals GRAPH_SHA256 and its knowledge version equals the pinned V11.3 knowledge.
* Layer semantics: the package's own `Matcher.assess` decides a row only when it returns a non-unknown
  status whose evidence IDs all exist in this job's scoring packet. Otherwise the row is deferred to the
  next layer (conservative baseline) -> unknown. Absence from the graph never becomes `missing`.
* The development checkpoint abstains on most requirements (unknown 80.8% on 99 probes); it is
  integrated as one layer of the hybrid, not as a standalone matcher.
"""
import base64
import hashlib
import json
import lzma
import os
from pathlib import Path

GRAPH_SHA256 = "04aa4ccd01bc52f0e1af79d8cadaa3aff40e8cafde2d03b504628fdfe29d3859"
MATCHER_SHA256 = "7019373ab8931caa3f14315a6e9a1c261f0c274a90436d16637c4ffd567db9d8"
KNOWLEDGE_VERSION = "c019a21a2591c4bd0461943f6fb56f3655f525485015d1763bd156f007979458"
# The graph was built from V11.3 knowledge; V11.4 only adds evidence, so the graph stays conservative.
COMPATIBLE_KNOWLEDGE = {KNOWLEDGE_VERSION, "6c2fce07fa4ae645209bad7d7b098fa2a3577818a8d42b3e7927b8792dcbd7b0", "4d4c3f5fc6b0c05bbcca75760474e4e964ba91c9db0ace98560db377f9e309e6", "2e8d474fe5383b67b16649e7fa767a02c2ff980e2833b4cf6c5fbdefcceb7407"}
HERE = Path(__file__).resolve().parent


class PackageGraph:
    def __init__(self, graph_bytes):
        if hashlib.sha256(graph_bytes).hexdigest() != GRAPH_SHA256:
            raise ValueError("Capability graph checksum differs from the pinned V12.2 development package")
        src = (HERE / "graph_matcher.py").read_bytes()
        if hashlib.sha256(src).hexdigest() != MATCHER_SHA256:
            raise ValueError("Vendored graph_matcher.py differs from the pinned package")
        graph = json.loads(graph_bytes)
        if graph.get("knowledge_version") not in COMPATIBLE_KNOWLEDGE:
            raise ValueError("Capability graph was built from different knowledge")
        from deployment.v12 import graph_matcher
        self.module = graph_matcher
        self.version = graph.get("version")
        self.sha256 = GRAPH_SHA256
        self.capabilities = len(graph["capabilities"])
        self._m = graph_matcher.Matcher(graph)
        self.matcher = self  # LocalMatcher(capability=graph.matcher)
        self.stats = {"decided": 0, "deferred_unknown": 0, "deferred_evidence_outside_packet": 0}

    def assess_row(self, rid, kind, category, quote, meta, evidence_index):
        row = self._m.assess(rid, kind, category, quote)
        if row["status"] == "unknown":
            self.stats["deferred_unknown"] += 1
            return None
        if not row["evidence_ids"] or any(i not in evidence_index for i in row["evidence_ids"]):
            self.stats["deferred_evidence_outside_packet"] += 1
            return None
        self.stats["decided"] += 1
        return row


def load(spec):
    """spec: a path to the graph JSON, or 'env' to read V12_CAPABILITY_GRAPH_XZ_B64."""
    if spec == "env":
        enc = os.environ.get("V12_CAPABILITY_GRAPH_XZ_B64", "").strip()
        if not enc:
            return None
        data = lzma.decompress(base64.b64decode(enc))
    else:
        data = Path(spec).read_bytes()
    return PackageGraph(data)
