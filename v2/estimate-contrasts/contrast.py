"""Import contrast(a,b,paired=False) after checking unit, order and missingness."""

import numpy as np
from scipy import stats
from math import sqrt


def describe(x):
    x = np.asarray(x, float)
    if x.ndim != 1 or len(x) < 2 or not np.isfinite(x).all():
        raise ValueError("require >=2 finite independent units per sample")
    return dict(
        n=len(x),
        mean=float(x.mean()),
        sd=float(x.std(ddof=1)),
        q1_median_q3=np.quantile(x, [0.25, 0.5, 0.75]).tolist(),
        min=float(x.min()),
        max=float(x.max()),
    )


def contrast(a, b, paired=False, alpha=0.05):
    if not 0 < alpha < 1:
        raise ValueError("alpha")
    a, b = np.asarray(a, float), np.asarray(b, float)
    aa, bb = describe(a), describe(b)
    r = dict(
        A=aa,
        B=bb,
        contrast="A minus B",
        alpha=alpha,
        alternative="two-sided",
        method="paired t" if paired else "Welch t",
    )
    if paired:
        if len(a) != len(b):
            raise ValueError("unmatched pairs")
        d = a - b
        r["differences"] = describe(d)
        delta = float(d.mean())
        se = float(d.std(ddof=1) / sqrt(len(d)))
        df = len(d) - 1
    else:
        delta = aa["mean"] - bb["mean"]
        va, vb = [x["sd"] ** 2 / x["n"] for x in [aa, bb]]
        se = sqrt(va + vb)
        df = (
            (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
            if se
            else None
        )
    r.update(effect=delta, se=se, df=df)
    if not se:
        return dict(
            r, p=None, ci=None, warning="degenerate variance; inference withheld"
        )
    h = float(stats.t.ppf(1 - alpha / 2, df) * se)
    r.update(
        t=delta / se,
        ci=[delta - h, delta + h],
        p=float(2 * stats.t.sf(abs(delta / se), df)),
    )
    ref = stats.ttest_rel(a, b) if paired else stats.ttest_ind(a, b, equal_var=False)
    if not np.isclose(ref.pvalue, r["p"], rtol=1e-8, atol=1e-14):
        raise ArithmeticError("disagreement with SciPy")
    return r


def holm(ps):
    p = np.asarray(ps, float)
    if (
        p.ndim != 1
        or not len(p)
        or not np.isfinite(p).all()
        or np.any((p < 0) | (p > 1))
    ):
        raise ValueError("complete p family required")
    idx = np.argsort(p)
    adj = np.empty_like(p)
    adj[idx] = np.minimum(1, np.maximum.accumulate(p[idx] * np.arange(len(p), 0, -1)))
    return adj.tolist()


def matched(left, right, keys, value, missing=(None, ""), alpha=0.05):
    """Unique key join before paired inference; return all omissions."""
    if not keys or isinstance(keys, str):
        raise ValueError("provide a list of unit identifiers")

    def index(rows):
        by = {}
        for r in rows:
            k = tuple(r[c] for c in keys)
            if any(x is None or not str(x).strip() for x in k) or k in by:
                raise ValueError("blank or duplicate pairing key")
            by[k] = r[value]
        return by

    a, b = index(left), index(right)
    err = dict(
        only_left=[k for k in a if k not in b],
        only_right=[k for k in b if k not in a],
        missing_value=[],
    )
    pairs = []
    for k, x in a.items():
        if k not in b:
            continue
        y = b[k]
        if x in missing or y in missing:
            err["missing_value"].append(k)
            continue
        if not np.isfinite([float(x), float(y)]).all():
            raise ValueError("declare missing or invalid entries before pairing")
        pairs.append((k, float(x), float(y)))
    result = (
        contrast([r[1] for r in pairs], [r[2] for r in pairs], True, alpha)
        if len(pairs) >= 2
        else None
    )
    return dict(
        keys=keys,
        excluded=err,
        n_pairs=len(pairs),
        estimate=result,
        warning=None if result else "fewer than two complete pairs",
    )
