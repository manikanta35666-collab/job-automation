"""Three interchangeable unit classifiers sharing one interface.

  tfidf_lr   TF-IDF (word + char) + Logistic Regression (native probabilities)
  tfidf_svm  TF-IDF (word + char) + LinearSVC with Platt calibration. Calibration
             scores come from grouped inner splits of the OUTER TRAINING fold; for
             each inner split, the vectorisers and the SVM are re-fitted on the
             inner-training part only, so no vocabulary or IDF from the inner
             calibration part leaks into the scores it is calibrated on. If
             calibration is impossible the model reports an uncalibrated margin
             and never abstains: a raw SVM margin is not a probability.
  minilm_lr  Frozen MiniLM embeddings per field + Logistic Regression

Input variants:
  text            unit text only (no structural features)
  text_struct     unit text + 10 structural features
  heading_struct  + nearest heading
  context_struct  + nearest heading, previous and next unit
"""
from collections import Counter

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import ComplementNB
from sklearn.svm import LinearSVC

from experiments.ml.grouping import grouped_folds

VARIANTS = {
    "text": (("text",), False),
    "text_struct": (("text",), True),
    "heading_struct": (("text", "heading"), True),
    "context_struct": (("text", "heading", "previous", "next"), True),
    # Same as context_struct plus JD language indicators (is_de, is_en) from example.extra["language"].
    "context_struct_lang": (("text", "heading", "previous", "next"), True),
}
LANG_VARIANTS = ("context_struct_lang",)
STRUCT_KEYS = ("n_words", "is_bullet", "ends_colon", "ends_question", "upper_ratio",
               "has_digit", "has_currency", "has_years", "heading_like", "relative_position")
PROBABILISTIC = ("lr_probability", "platt_calibrated_probability")
TFIDF_MODELS = ("tfidf_lr", "tfidf_svm", "tfidf_cnb", "hier_tfidf_lr")
DENSE_MODELS = ("minilm_lr", "e5_lr")
COMBINED_MODELS = ("tfidf_e5_lr",)
ALL_MODELS = TFIDF_MODELS + DENSE_MODELS + COMBINED_MODELS


def structure_matrix(examples, lang=False):
    rows = [[e.structure[k] for k in STRUCT_KEYS] for e in examples]
    if lang:
        rows = [r + [float(e.extra.get("language") == "de"), float(e.extra.get("language") == "en")]
                for r, e in zip(rows, examples)]
    return np.array(rows, dtype=np.float64)


class TfidfFeatures:
    def __init__(self, variant, max_features):
        self.fields, self.structural = VARIANTS[variant]
        self.lang = variant in LANG_VARIANTS
        self.max_features = max_features
        self.vectorizers = {}

    def _make(self, field):
        if field == "text":
            # Word n-grams plus character n-grams: robust to German/English mixes and typos.
            return [TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1, max_features=self.max_features,
                                    lowercase=True, token_pattern=r"(?u)\b\w+\b"),
                    TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2,
                                    max_features=self.max_features, lowercase=True)]
        return [TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1, max_features=self.max_features // 4,
                                lowercase=True, token_pattern=r"(?u)\b\w+\b")]

    def fit_transform(self, examples):
        blocks = []
        for f in self.fields:
            docs = [getattr(e, f) or "" for e in examples]
            self.vectorizers[f] = []
            for v in self._make(f):
                try:
                    blocks.append(v.fit_transform(docs))
                    self.vectorizers[f].append(v)
                except ValueError:  # empty vocabulary (e.g. no headings in this fold)
                    pass
        return self._finish(blocks, examples)

    def transform(self, examples):
        blocks = []
        for f in self.fields:
            docs = [getattr(e, f) or "" for e in examples]
            for v in self.vectorizers.get(f, []):
                blocks.append(v.transform(docs))
        return self._finish(blocks, examples)

    def _finish(self, blocks, examples):
        if self.structural:
            blocks.append(sparse.csr_matrix(structure_matrix(examples, self.lang)))
        if not blocks:
            raise ValueError("No features: empty vocabulary and no structural features")
        return sparse.hstack(blocks).tocsr()


class MiniLMFeatures:
    def __init__(self, variant, encoder):
        self.fields, self.structural = VARIANTS[variant]
        self.lang = variant in LANG_VARIANTS
        self.encoder = encoder

    def fit_transform(self, examples):
        return self.transform(examples)  # frozen encoder: nothing to fit

    def transform(self, examples):
        parts = [self.encoder.encode([getattr(e, f) or "" for e in examples]) for f in self.fields]
        if self.structural:
            parts.append(structure_matrix(examples, self.lang))
        return np.hstack(parts)


class CombinedFeatures:
    """TF-IDF (fitted on training data) next to frozen dense embeddings, one sparse matrix."""

    def __init__(self, variant, max_features, encoder):
        self.tfidf = TfidfFeatures(variant, max_features)
        self.dense = MiniLMFeatures(variant, encoder)
        self.dense.structural = False  # structural features already come with the TF-IDF block

    @property
    def encoder(self):
        return self.dense.encoder

    @encoder.setter
    def encoder(self, value):
        self.dense.encoder = value

    def fit_transform(self, examples):
        return sparse.hstack([self.tfidf.fit_transform(examples), sparse.csr_matrix(self.dense.transform(examples))]).tocsr()

    def transform(self, examples):
        return sparse.hstack([self.tfidf.transform(examples), sparse.csr_matrix(self.dense.transform(examples))]).tocsr()


class _Degenerate:
    """Used when a fold's training data has a single learnable class."""

    def __init__(self, label):
        self.classes_ = np.array([label])

    def predict_proba(self, X):
        return np.ones((X.shape[0], 1))


def _decision_matrix(svc, X):
    d = svc.decision_function(X)
    return np.vstack([-d, d]).T if d.ndim == 1 else d


class PlattCalibratedSVM:
    """LinearSVC with one-vs-rest Platt scaling fitted on leakage-free inner scores.

    make_features is a factory: every inner split and the final model get a fresh,
    unfitted feature extractor.
    """

    def __init__(self, make_features, c, seed):
        self.make_features, self.c, self.seed = make_features, c, seed

    def _svc(self):
        return LinearSVC(C=self.c, class_weight="balanced", random_state=self.seed, max_iter=10000)

    def fit(self, examples, labels, inner_splits):
        self.classes_ = np.array(sorted(set(labels)))
        y = np.array(labels)
        scores = np.zeros((len(examples), len(self.classes_)))
        for tr, va in inner_splits:
            feats = self.make_features()
            X_tr = feats.fit_transform([examples[i] for i in tr])  # inner-training part only
            svc = self._svc().fit(X_tr, y[tr])
            if list(svc.classes_) != list(self.classes_):
                raise ValueError("Inner split lacks a class")
            scores[va] = _decision_matrix(svc, feats.transform([examples[i] for i in va]))
        self.calibrators = []
        for k, c in enumerate(self.classes_):
            target = (y == c).astype(int)
            self.calibrators.append(LogisticRegression(C=1e4, max_iter=1000).fit(scores[:, [k]], target))
        self.features = self.make_features()
        self.svc = self._svc().fit(self.features.fit_transform(examples), y)
        return self

    def predict_proba_examples(self, examples):
        d = _decision_matrix(self.svc, self.features.transform(examples))
        p = np.column_stack([cal.predict_proba(d[:, [k]])[:, 1] for k, cal in enumerate(self.calibrators)])
        return p / np.clip(p.sum(axis=1, keepdims=True), 1e-12, None)


def inner_splits(examples, labels, n, seed):
    """Grouped inner splits where every inner-training part contains every class; else None."""
    try:
        folds = grouped_folds(examples, n, seed + 1)
    except ValueError:
        return None
    if len(folds) < 2:
        return None
    classes = set(labels)
    for tr, va in folds:
        if {labels[i] for i in tr} != classes:
            return None
    return folds


class _Head:
    """A fitted classification head: either feature extractor + estimator, or a calibrated SVM."""

    def __init__(self, ctype, classes, features=None, estimator=None, svm=None):
        self.ctype, self.classes, self.features, self.estimator, self.svm = ctype, classes, features, estimator, svm

    def scores(self, examples):
        if self.svm is not None:
            return self.svm.predict_proba_examples(examples)
        X = self.features.transform(examples)
        if self.ctype == "uncalibrated_margin":
            return _decision_matrix(self.estimator, X)
        return self.estimator.predict_proba(X)

    def detach_encoder(self):
        for obj in (self.features, getattr(self.svm, "features", None)):
            if obj is not None and hasattr(obj, "encoder"):
                obj.encoder = None


class _HierHead:
    """Binary qualification detector + multiclass head for everything else.

    The binary decision threshold maximises qualification F1 on out-of-fold
    probabilities from grouped inner splits of the TRAINING data (features
    re-fitted per inner split); it never sees validation data.
    """

    ctype = "lr_probability"

    def __init__(self, make_features, config):
        self.make_features, self.config = make_features, config

    def _lr(self):
        return LogisticRegression(C=self.config.lr_c, class_weight="balanced", max_iter=5000, random_state=self.config.seed)

    def fit(self, examples, labels, report):
        y = np.array([lab == "qualification" for lab in labels], dtype=int)
        threshold, grid_f1 = 0.5, None
        splits = inner_splits(examples, [str(v) for v in y], self.config.calibration_folds, self.config.seed)
        if splits is not None:
            probs = np.zeros(len(examples))
            for tr, va in splits:
                feats = self.make_features()
                clf = self._lr().fit(feats.fit_transform([examples[i] for i in tr]), y[tr])
                probs[va] = clf.predict_proba(feats.transform([examples[i] for i in va]))[:, 1]
            best = (-1, 0.5)
            for t in np.arange(0.1, 0.91, 0.05):
                p = probs >= t
                tp, fp, fn = int((p & (y == 1)).sum()), int((p & (y == 0)).sum()), int((~p & (y == 1)).sum())
                f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
                if f1 > best[0]:
                    best = (f1, round(float(t), 2))
            grid_f1, threshold = best
        self.threshold = threshold
        self.bin_features = self.make_features()
        self.binary = self._lr().fit(self.bin_features.fit_transform(examples), y)
        rest = [(e, lab) for e, lab in zip(examples, labels) if lab != "qualification"]
        counts = Counter(lab for _, lab in rest)
        keep = {c for c, n in counts.items() if n >= self.config.min_class_train_examples}
        rest = [(e, lab) for e, lab in rest if lab in keep]
        self.rest_features = self.make_features()
        self.rest = self._lr().fit(self.rest_features.fit_transform([e for e, _ in rest]), [lab for _, lab in rest])
        self.classes = np.array(["qualification"] + list(self.rest.classes_))
        report.update({"confidence_type": "lr_probability", "binary_threshold": threshold,
                       "threshold_inner_f1": grid_f1, "threshold_source": "grouped inner splits of training data"
                       if splits is not None else "default 0.5 (inner splits unavailable)",
                       "classes": sorted(set(self.classes)), "dropped_rare_classes": sorted(set(counts) - keep)})
        return self

    def scores(self, examples):
        pq = self.binary.predict_proba(self.bin_features.transform(examples))[:, 1]
        pr = self.rest.predict_proba(self.rest_features.transform(examples))
        # Qualification wins if and only if its probability clears the learned threshold.
        # (Fixed: below the threshold the raw pq could still win the argmax against small
        # "rest" scores, so the threshold was only enforced in one direction.)
        out = np.zeros((len(examples), len(self.classes)))
        out[:, 0] = np.where(pq >= self.threshold, 1.0 + pq, -1.0)
        out[:, 1:] = pr * (1 - pq)[:, None]
        conf = np.where(pq >= self.threshold, pq, (pr * (1 - pq)[:, None]).max(axis=1))
        self._last_confidence = conf
        return out

    def detach_encoder(self):
        for obj in (self.bin_features, self.rest_features):
            if hasattr(obj, "encoder"):
                obj.encoder = None


class UnitClassifier:
    def __init__(self, model, variant, config, encoder=None):
        if model not in ALL_MODELS:
            raise ValueError(f"Unknown model {model}")
        if variant not in VARIANTS:
            raise ValueError(f"Unknown variant {variant}")
        if model in DENSE_MODELS + COMBINED_MODELS and encoder is None:
            raise ValueError(f"{model} requires an encoder")
        self.model, self.variant, self.config, self.encoder = model, variant, config, encoder
        self.name = f"{model}__{variant}"
        self.fit_report = {}

    def _features(self):
        if self.model in DENSE_MODELS:
            return MiniLMFeatures(self.variant, self.encoder)
        if self.model in COMBINED_MODELS:
            return CombinedFeatures(self.variant, self.config.tfidf_max_features, self.encoder)
        return TfidfFeatures(self.variant, self.config.tfidf_max_features)

    def _fit_head(self, examples, labels, report):
        """Fit one head; drops classes too rare to learn in this fold."""
        cfg = self.config
        counts = Counter(labels)
        keep = {c for c, n in counts.items() if n >= cfg.min_class_train_examples}
        idx = [i for i, y in enumerate(labels) if y in keep]
        ex = [examples[i] for i in idx]
        ys = [labels[i] for i in idx]
        report.update({"dropped_rare_classes": sorted(set(counts) - keep), "train_size": len(ys), "classes": sorted(keep)})
        if not ys:
            return None
        if len(keep) == 1:
            report["confidence_type"] = "degenerate_single_class"
            feats = self._features()
            feats.fit_transform(ex)
            return _Head("degenerate_single_class", np.array([ys[0]]), feats, _Degenerate(ys[0]))
        if self.model == "tfidf_svm":
            splits = inner_splits(ex, ys, cfg.calibration_folds, cfg.seed)
            if splits is not None:
                svm = PlattCalibratedSVM(self._features, cfg.svm_c, cfg.seed).fit(ex, ys, splits)
                report["confidence_type"] = "platt_calibrated_probability"
                report["calibration"] = f"Platt on {len(splits)} grouped inner splits; preprocessing re-fitted per inner split"
                return _Head("platt_calibrated_probability", svm.classes_, svm=svm)
            feats = self._features()
            est = LinearSVC(C=cfg.svm_c, class_weight="balanced", random_state=cfg.seed, max_iter=10000)
            est.fit(feats.fit_transform(ex), ys)
            report["confidence_type"] = "uncalibrated_margin"
            report["calibration"] = "unavailable: too few groups or classes for inner splits; abstention disabled"
            return _Head("uncalibrated_margin", est.classes_, feats, est)
        if self.model == "hier_tfidf_lr" and report is self.fit_report.get("semantic") and "qualification" in keep:
            return _HierHead(self._features, cfg).fit(ex, ys, report)
        feats = self._features()
        if self.model == "tfidf_cnb":
            est = ComplementNB(alpha=0.3)
            est.fit(feats.fit_transform(ex), ys)
            report["confidence_type"] = "nb_probability"
            return _Head("nb_probability", est.classes_, feats, est)
        est = LogisticRegression(C=cfg.lr_c, class_weight="balanced", max_iter=5000, random_state=cfg.seed)
        est.fit(feats.fit_transform(ex), ys)
        report["confidence_type"] = "lr_probability"
        return _Head("lr_probability", est.classes_, feats, est)

    def fit(self, examples):
        self.fit_report = {"semantic": {}, "strength": {}}
        self.semantic = self._fit_head(examples, [e.label for e in examples], self.fit_report["semantic"])
        if self.semantic is None:
            raise ValueError("No learnable semantic classes in training data")
        quals = [e for e in examples if e.label == "qualification" and e.strength]
        self.strength = self._fit_head(quals, [e.strength for e in quals], self.fit_report["strength"]) if quals else None
        return self

    def predict(self, examples, abstain_threshold=None):
        threshold = self.config.abstain_threshold if abstain_threshold is None else abstain_threshold
        head = self.semantic
        scores = head.scores(examples)
        top = scores.argmax(axis=1)
        out = []
        confidences = getattr(head, "_last_confidence", None)
        for i in range(len(examples)):
            label = str(head.classes[top[i]])
            conf = float(confidences[i]) if confidences is not None else float(scores[i, top[i]])
            abstained = head.ctype in PROBABILISTIC and conf < threshold
            out.append({"raw_label": label, "confidence": conf, "confidence_type": head.ctype,
                        "abstained": abstained, "semantic_label": "unknown" if abstained else label,
                        "requirement_strength": ""})
        qual = [i for i, p in enumerate(out) if p["semantic_label"] == "qualification"]
        if qual:
            if self.strength is None:
                for i in qual:
                    out[i]["requirement_strength"] = "unspecified"
                    out[i]["strength_confidence_type"] = "no_strength_model"
            else:
                s = self.strength.scores([examples[i] for i in qual])
                for j, i in enumerate(qual):
                    k = int(s[j].argmax())
                    out[i]["requirement_strength"] = str(self.strength.classes[k])
                    out[i]["strength_confidence"] = float(s[j, k])
                    out[i]["strength_confidence_type"] = self.strength.ctype
        return out

    def semantic_proba(self, examples, classes):
        """Probability-like matrix over `classes` (missing classes get 0); rows sum to 1."""
        scores = self.semantic.scores(examples)
        if self.semantic.ctype not in PROBABILISTIC + ("nb_probability", "degenerate_single_class"):
            e = np.exp(scores - scores.max(axis=1, keepdims=True))
            scores = e / e.sum(axis=1, keepdims=True)
        scores = np.clip(scores, 0, None)
        scores = scores / np.clip(scores.sum(axis=1, keepdims=True), 1e-12, None)
        out = np.zeros((len(examples), len(classes)))
        index = {c: i for i, c in enumerate(classes)}
        for j, c in enumerate(self.semantic.classes):
            if str(c) in index:
                out[:, index[str(c)]] = scores[:, j]
        return out

    def detach_encoder(self):
        self.encoder = None
        for head in (self.semantic, self.strength):
            if head is not None:
                head.detach_encoder()
