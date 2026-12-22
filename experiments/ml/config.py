"""Shared settings for the ML classification experiments. CPU-only, no paid APIs."""
from dataclasses import dataclass, asdict
import hashlib
import json

FRAMEWORK_VERSION = "ml-classification-v0.4"

# Gold classes the classifiers learn. "unclear" and "mixed_content" are excluded:
# the evaluator excludes them from resolved metrics, so training on them would be
# inconsistent with how every approach is scored.
EXCLUDED_GOLD = ("unclear", "mixed_content")
ABSTAIN = "unknown"

# Annotation provenance values match evaluate_extraction.py, plus an explicit
# synthetic mode that is only valid in tests.
PROVENANCE = ("human_verified", "ai_assisted_draft", "unverified", "synthetic")

MODELS = ("tfidf_lr", "tfidf_svm", "minilm_lr")
# text: unit text only. *_struct: plus 10 structural features. heading/context add
# the nearest heading, and previous/next units.
INPUT_VARIANTS = ("text", "text_struct", "heading_struct", "context_struct")

MINILM_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
# Hugging Face commit of the model repo ("main" as of 2026-06-01). Verified at load time.
MINILM_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
E5_MODEL = "intfloat/multilingual-e5-small"
# Hugging Face commit of the model repo ("main" as of 2026-04-02). Verified at load time.
E5_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
E5_PREFIX = "query: "
E5_BASE_MODEL = "intfloat/multilingual-e5-base"
# Hugging Face commit of the model repo ("main" as of 2026-04-02). Verified at load time.
E5_BASE_REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"


@dataclass(frozen=True)
class ExperimentConfig:
    seed: int = 11701
    n_splits: int = 5
    # Fewer independent JD groups than this makes CV meaningless.
    min_groups: int = 3
    # A class needs at least this many training examples in a fold to be learnable.
    min_class_train_examples: int = 3
    # Abstain ("unknown") when a probability-type confidence is below this. Default 0:
    # always predict. On the AI-draft labels a 0.5 threshold made logistic regression
    # abstain on 765-1270 of 1580 units and cut qualification recall from 84% to 55%;
    # missing a critical requirement costs more than a wrong label. Choose a non-zero
    # threshold only from the development risk-coverage tables.
    abstain_threshold: float = 0.0
    # JDs whose word-shingle Jaccard similarity reaches this share a CV group.
    duplicate_jaccard: float = 0.5
    # Same normalised company name always shares a CV group (shared boilerplate).
    group_by_company: bool = True
    # Inner grouped folds used to calibrate the SVM inside each outer training fold.
    calibration_folds: int = 3
    tfidf_max_features: int = 20000
    lr_c: float = 1.0
    svm_c: float = 1.0
    minilm_model: str = MINILM_MODEL
    minilm_revision: str = MINILM_REVISION
    embed_batch_size: int = 64
    # Add an ML-semantic + rule-strength column for every ML configuration.
    hybrid_rule_strength: bool = True
    models: tuple = MODELS
    input_variants: tuple = INPUT_VARIANTS

    def digest(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, default=list).encode()).hexdigest()[:16]

    def as_dict(self):
        return asdict(self)
