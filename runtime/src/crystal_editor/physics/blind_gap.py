"""Blind predicted probability of a source gap > 0.05 eV. Never imported by search."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
import math
from functools import lru_cache

import numpy as np
import spglib
from ase.data import covalent_radii
from pymatgen.core import Element, Structure
from scipy.special import logit
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    auc,
    average_precision_score,
    brier_score_loss,
    log_loss,
    precision_recall_curve,
    roc_auc_score,
)

from crystal_editor.physics.editor_geometry import ratio


# ===========================================================
#                Model Seed & Element Features
# ===========================================================
SEED = 60119


@lru_cache(None)
def element(s):
    """Collect periodic properties for a single element."""
    e = Element(s)
    return np.array(
        [
            e.Z,
            e.row,
            e.group,
            float(e.X) if math.isfinite(e.X) else -1,
            float(covalent_radii[e.Z]),
            e.block == "d",
            e.block == "f",
            e.is_metal,
            e.is_alkali,
            e.is_alkaline,
            e.is_halogen,
            e.is_chalcogen,
            e.is_metalloid,
            float(e.atomic_mass),
        ],
        float,
    )


@lru_cache(maxsize=8192)
def balance(counts, wide):
    """Test whether the allowed oxidation states can balance the composition."""
    data = sorted((Element(s), w) for s, w in counts)
    data.sort(key=lambda t: (float(t[0].X), t[0].Z))
    for j in range(1, len(data)):
        if not data[j - 1][0].X < data[j][0].X:
            continue
        q = {0}
        for i, (e, w) in enumerate(data):
            states = e.oxidation_states if wide else e.common_oxidation_states
            q = {
                old + int(v) * w
                for old in q
                for v in states
                if v and (v > 0) == (i < j)
            }
        if 0 in q:
            return 1
    return 0


# ===========================================================
#                    Crystal Representation
# ===========================================================
def representation(x):
    """Build the numeric feature vector for one crystal."""
    c = Structure(*x)
    names = x[1]
    counts = ratio(names)
    z = np.asarray(c.atomic_numbers)
    props = np.array([element(s) for s in names])
    features = [
        *props.mean(axis=0),
        *props.std(axis=0),
        *props.min(axis=0)[:5],
        *props.max(axis=0)[:5],
        *np.bincount(props[:, 2].astype(int), minlength=19)[1:19] / len(c),
        balance(counts, False),
        balance(counts, True),
        len(counts),
        len(c),
        c.volume / len(c),
    ]
    ds = spglib.get_symmetry_dataset(
        (c.lattice.matrix, c.frac_coords, z), symprec=0.10, angle_tolerance=5
    )
    if ds is None:
        raise ValueError("Unresolved symmetry on blind side")
    _, ids = np.unique(ds.mapping_to_primitive, return_index=True)
    features.extend(
        [
            ds.number,
            len(ids),
            int(z[ids].sum() % 2),
            len(set(ds.equivalent_atoms)),
            int(np.any(np.all(ds.rotations == -np.eye(3), axis=(1, 2)))),
        ]
    )
    a, b, _, d = c.get_neighbor_list(7)
    minimum = np.full(len(c), 7.0)
    np.minimum.at(minimum, a, d)
    mask = d <= 1.25 * minimum[a]
    a, b, d = a[mask], b[mask], d[mask]
    cn = np.bincount(a, minlength=len(c))
    for values in (
        minimum,
        cn,
        np.abs(props[a, 3] - props[b, 3]),
        d / (props[a, 4] + props[b, 4]),
        (z[a] == z[b]).astype(float),
    ):
        features.extend(
            (np.mean(values), np.std(values), np.min(values), np.max(values))
            if len(values)
            else [0.0] * 4
        )
    assert np.isfinite(features).all()
    return list(map(float, features))


# ===========================================================
#                Validation & Sample Selection
# ===========================================================
def validation(y, p):
    """Measure discrimination and calibration on the held-out split."""
    bins = []
    ece = 0.0
    for k in range(10):
        b = (p >= k / 10) & ((p < (k + 1) / 10) if k < 9 else (p <= 1))
        if b.any():
            bins.append(
                {
                    "bin": k,
                    "n": int(b.sum()),
                    "mean": float(p[b].mean()),
                    "obs": float(y[b].mean()),
                }
            )
            ece += b.mean() * abs(p[b].mean() - y[b].mean())
    precision, recall, _ = precision_recall_curve(y, p)
    return {
        "n": len(y),
        "positive": int(y.sum()),
        "prevalence": float(y.mean()),
        "auroc": float(roc_auc_score(y, p)),
        "ap": float(average_precision_score(y, p)),
        "pr_auc": float(auc(recall, precision)),
        "brier": float(brier_score_loss(y, p)),
        "log_loss": float(log_loss(y, p)),
        "ece10": float(ece),
        "calibration": bins,
    }


def records(data, split, removed=None):
    """Select reference records after removing blocked families."""
    removed = set(removed or ())
    items = {role: [] for role in ("training", "calibration", "validation", "blocked")}
    for k in sorted(data):
        base = split["membership"][k]
        role = "blocked" if split["groups"][k] in removed else base
        items[role].append(k)
    seen = [set(), set(), set()]
    for role, ids in items.items():
        attrs = [
            {ratio(data[k][0][1]) for k in ids},
            {split["families"][k] for k in ids},
            {split["groups"][k] for k in ids},
        ]
        for old, new in zip(seen, attrs, strict=True):
            assert old.isdisjoint(new)
            old.update(new)
    assert all(
        data[k][1] is not None
        for role in items
        if role != "blocked"
        for k in items[role]
    )
    assert sum(data[k][1] is None for k in items["blocked"]) == 813
    return items


# ===========================================================
#                     Ensemble Calibration
# ===========================================================
def raw(models, x):
    """Average positive-class probabilities from both classifiers."""
    return 0.5 * (models[0].predict_proba(x)[:, 1] + models[1].predict_proba(x)[:, 1])


def calibration_input(p):
    """Clip probabilities before converting them to calibration logits."""
    return logit(np.clip(p, 1e-5, 1 - 1e-5)).reshape(-1, 1)


# ===========================================================
#                     Fitting & Prediction
# ===========================================================
def fit(data, split, features, removed=None):
    """Fit the two classifiers and calibrate their combined probabilities."""
    items = records(data, split, removed)

    def xy(name):
        """Assemble features and labels for one split."""
        ids = items[name]
        x = np.asarray([features[k] for k in ids], float)
        y = np.array([data[k][1] for k in ids], int)
        assert set(y) == {0, 1}
        return x, y

    # 训练集拟合分类器，校准集拟合概率映射，验证集只用于检验。
    X, Y = xy("training")
    a, b = xy("calibration")
    u, v = xy("validation")
    models = [
        ExtraTreesClassifier(
            n_estimators=360, min_samples_leaf=2, random_state=SEED, n_jobs=1
        ),
        HistGradientBoostingClassifier(
            max_iter=120,
            max_leaf_nodes=15,
            l2_regularization=1.0,
            min_samples_leaf=12,
            learning_rate=0.065,
            early_stopping=False,
            random_state=SEED,
        ),
    ]
    for model in models:
        model.fit(X, Y)
    cal = LogisticRegression(C=1.0, random_state=SEED).fit(
        calibration_input(raw(models, a)), b
    )
    assert cal.coef_[0, 0] > 0
    pred = raw(models, u)
    calibrated = cal.predict_proba(calibration_input(pred))[:, 1]
    stats = {
        "fitting": {
            k: {
                "rows": len(ids),
                "components": len({split["groups"][i] for i in ids}),
                "positive": int(sum(data[i][1] for i in ids))
                if k != "blocked"
                else None,
            }
            for k, ids in items.items()
        },
        "raw": validation(v, pred),
        "calibrated": validation(v, calibrated),
        "coefficients": [float(cal.coef_[0, 0]), float(cal.intercept_[0])],
        "overlap": {"composition": 0, "wide_family": 0, "component": 0, "holdout": 0},
        "blocked_by_finals": len(removed or ()),
        "seed": SEED,
        "feature_count": X.shape[1],
    }
    return (models, cal), stats


def predict(bundle, features):
    """Apply the fitted ensemble and its calibration model."""
    models, cal = bundle
    return cal.predict_proba(calibration_input(raw(models, np.asarray(features))))[:, 1]


if __name__ == "__main__":
    from crystal_editor.physics.editor_split import load, store

    data = load("reference")
    split = load("group_split")
    items = records(data, split)
    features = {
        k: representation(data[k][0])
        for name, ids in items.items()
        if name != "blocked"
        for k in ids
    }
    _, stats = fit(data, split, features)
    print(json.dumps(stats["calibrated"]), flush=True)
    store("g_validation", {"features": features, "metrics": stats})
