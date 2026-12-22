"""Load the restored private V11 runtime (engines + knowledge) for local evaluation.

The runtime is restored by deployment/restore_v11.py into $RUNNER_TEMP/v11-private (owner-only,
pinned checksums). Nothing here imports OpenAI or needs an API key. Private files are read in
place and never copied into the repository or into uploaded artifacts.
"""
import hashlib
import importlib
import os
import sys
from pathlib import Path

KNOWLEDGE_VERSION = "c019a21a2591c4bd0461943f6fb56f3655f525485015d1763bd156f007979458"
# V11.4 (V8.4 knowledge, 2026-12-09) extends V11.3; both are verified by restore_v11.py.
KNOWLEDGE_VERSIONS = {KNOWLEDGE_VERSION, "6c2fce07fa4ae645209bad7d7b098fa2a3577818a8d42b3e7927b8792dcbd7b0", "4d4c3f5fc6b0c05bbcca75760474e4e964ba91c9db0ace98560db377f9e309e6", "2e8d474fe5383b67b16649e7fa767a02c2ff980e2833b4cf6c5fbdefcceb7407"}
CONTRACT_SHA256 = "f7203554f3643b0588a28db94b85a8ce8ff3bc5fdcece77a02c1a550f4548e6f"


class Private:
    """Handles to the private modules and knowledge. Never serialize this object."""

    def __init__(self, root=None):
        self.root = Path(root or Path(os.environ["RUNNER_TEMP"]) / "v11-private")
        engines = self.root / "engines"
        if not (engines / "requirement_engine.py").is_file():
            raise FileNotFoundError("Private runtime not restored (run deployment/restore_v11.py)")
        if hashlib.sha256((engines / "requirement_engine.py").read_bytes()).hexdigest() != CONTRACT_SHA256:
            raise ValueError("requirement_engine.py is not the pinned 9.4.0 contract")
        if str(engines) not in sys.path:
            sys.path.insert(0, str(engines))
        # The repository has its own top-level `ai` package; the private runtime ships `ai/knowledge_retrieval.py`.
        # Extend the already-imported package's search path instead of shadowing either.
        ai = sys.modules.get("ai") or importlib.import_module("ai")
        if str(engines / "ai") not in list(ai.__path__):
            ai.__path__.append(str(engines / "ai"))
        self.req = importlib.import_module("requirement_engine")
        self.hy = importlib.import_module("hybrid_retrieval")
        self.v941 = importlib.import_module("v941")
        self.ma = importlib.import_module("matching_v951")
        self.me = importlib.import_module("matching_engine")
        self.Knowledge = importlib.import_module("ai.knowledge_retrieval").Knowledge
        self.knowledge_root = self.root / "knowledge"
        self.kb = self.Knowledge(self.knowledge_root)
        if self.kb.version not in KNOWLEDGE_VERSIONS:
            raise ValueError("Knowledge version differs from the pinned V11.3-V11.5 knowledge")
        try:
            self.be = importlib.import_module("bullet_engine")
        except Exception as e:  # resume packet check reports this; retrieval/matching do not need it
            self.be, self.be_error = None, f"{type(e).__name__}: {e}"[:200]

    def openai_index(self):
        """The original text-embedding-3-small index, kept for rollback (loaded offline, checksum-verified)."""
        return self.req.load_index(self.kb, self.root / "index")

    def confirmed_metrics(self):
        import json
        rows = json.loads((self.knowledge_root / "confirmed_metrics.json").read_text())
        return {m["id"]: m for m in rows if m["status"] == "candidate_confirmed" and m["automatic_generation_allowed"] is True}
