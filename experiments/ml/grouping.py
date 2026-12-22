"""Leakage-safe CV groups and deterministic grouped folds.

A JD's units never cross folds. JDs from the same company, or with near-duplicate
text (shared boilerplate, cross-posted roles), are merged into one group so a model
cannot score well by memorising boilerplate it saw in training (review M7).
"""
import random
import re
import unicodedata
from collections import defaultdict


def company_key(name):
    s = unicodedata.normalize("NFKC", str(name or "")).casefold()
    return re.sub(r"[\W_]+", "", s)


def shingles(text, n=3):
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
    return set(zip(*(words[i:] for i in range(n)))) if len(words) >= n else set()


def assign_groups(examples, jaccard=0.5, by_company=True):
    """Union-find over JDs; sets example.group in place and returns {job_id: group}."""
    jobs = {}
    for e in examples:
        jobs.setdefault(e.job_id, {"company": e.company, "text": []})["text"].append(e.text)
    ids = sorted(jobs)
    parent = {j: j for j in ids}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = root(a), root(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    sh = {j: shingles(" ".join(jobs[j]["text"])) for j in ids}
    for i, a in enumerate(ids):
        for b in ids[:i]:
            if by_company and company_key(jobs[a]["company"]) and company_key(jobs[a]["company"]) == company_key(jobs[b]["company"]):
                union(a, b)
                continue
            sa, sb = sh[a], sh[b]
            if sa and sb and len(sa & sb) / len(sa | sb) >= jaccard:
                union(a, b)
    mapping = {j: "G:" + root(j) for j in ids}
    for e in examples:
        e.group = mapping[e.job_id]
    return mapping


def grouped_folds(examples, n_splits, seed):
    """Deterministic grouped K-fold: greedy size balancing with seeded tie-breaks.

    Returns a list of (train_indices, validation_indices). Raises when there are
    fewer groups than folds would require.
    """
    sizes = defaultdict(int)
    for e in examples:
        sizes[e.group] += 1
    groups = sorted(sizes)
    if len(groups) < 2:
        raise ValueError("Need at least two independent JD groups for cross-validation")
    k = min(n_splits, len(groups))
    rng = random.Random(seed)
    rng.shuffle(groups)
    groups.sort(key=lambda g: -sizes[g])  # stable: shuffle decides ties
    load = [0] * k
    fold_of = {}
    for g in groups:
        f = min(range(k), key=lambda i: (load[i], i))
        fold_of[g] = f
        load[f] += sizes[g]
    folds = []
    for f in range(k):
        val = [i for i, e in enumerate(examples) if fold_of[e.group] == f]
        train = [i for i, e in enumerate(examples) if fold_of[e.group] != f]
        folds.append((train, val))
    return folds
