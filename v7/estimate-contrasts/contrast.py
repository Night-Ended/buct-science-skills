"""Directed effects. Only use the array API after checking the analysis units."""
import math
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from source import missing_test
import statistics
import itertools
import numpy as np
from scipy import stats


def real(x):
    """Accept finite numbers or strict ASCII decimal notation. No implicit grouping."""
    if isinstance(x, str):
        x=x.strip()
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?",x):
            raise ValueError("nondecimal input")
        try:
            x=Decimal(x)
        except InvalidOperation as exc:
            raise ValueError("out of decimal range") from exc
    if isinstance(x,(bool,np.bool_)) or not isinstance(x,(int,float,Decimal,np.integer,np.floating)):
        raise ValueError("not a measurement")
    try:
        y=float(x)
    except (OverflowError,ValueError) as exc:
        raise ValueError("rescale input") from exc
    if not math.isfinite(y) or (y==0 and x!=0):
        raise ValueError("nonfinite or underflow")
    return y


def vector(values):
    if isinstance(values,(str,bytes)) or np.ndim(values)!=1:
        raise ValueError("one dimensional observations required")
    return np.array([real(x) for x in values],dtype=float)


def describe(x):
    x = vector(x)
    if x.ndim != 1 or len(x) < 2 or not np.isfinite(x).all():
        raise ValueError("require >=2 finite independent units per sample")
    a = x.tolist()
    return dict(n=len(x), mean=statistics.mean(a), sd=statistics.stdev(a),
                q1_median_q3=np.quantile(x, [0.25, 0.5, 0.75]).tolist(),
                min=min(a), max=max(a))


def contrast(a, b, paired=False, alpha=0.05):
    if not 0 < alpha < 1 or not isinstance(paired, bool):
        raise ValueError("check alpha and paired")
    a, b = vector(a), vector(b)
    aa, bb = describe(a), describe(b)
    notes = []
    r = dict(A=aa, B=bb, contrast="A minus B", alpha=alpha, alternative="two-sided",
             method="paired t" if paired else "Welch t", cautions=notes)
    if min(len(a), len(b)) < 5:
        notes.append("tiny sample: inspect observations; shape assumptions uncertain")
    if paired:
        if len(a) != len(b):
            raise ValueError("unmatched pairs")
        diff = r["differences"] = describe(a - b)
        delta, se, df = diff["mean"], diff["sd"] / math.sqrt(len(a)), len(a)-1
        # A constant shift can acquire a few ulps of dispersion during subtraction.
        precision = max(math.ulp(abs(float(z))) for z in itertools.chain(a, b))
        unresolved = diff["sd"] <= 4 * precision
        scale, denom = diff["sd"], "SD of paired differences"
    else:
        # Round once, after subtraction. Raw inputs have already been converted
        # to binary64. The separately reported means may each be rounded.
        def exact_mean(values):
            return sum(map(Fraction.from_float, values.tolist()), Fraction()) / len(values)
        delta = float(exact_mean(a) - exact_mean(b))
        sa, sb = [x["sd"] / math.sqrt(x["n"]) for x in (aa, bb)]
        se = math.hypot(sa, sb)
        df = 1 / ((sa/se)**4/(len(a)-1) + (sb/se)**4/(len(b)-1)) if se else None
        unresolved = any(0 < x["sd"] <= 4*math.ulp(abs(x["mean"])) for x in (aa, bb))
        if not aa["sd"] or not bb["sd"]:
            notes.append("constant group; inspect measurement resolution")
        elif max(aa["sd"], bb["sd"]) > 2 * min(aa["sd"], bb["sd"]):
            notes.append("SD ratio > 2; Welch and original-scale interval retained")
        scale = math.hypot(aa["sd"], bb["sd"]) / math.sqrt(2)
        denom = "root mean of two sample variances (equal group weights)"
    if not all(map(math.isfinite, [delta, se, scale])):
        raise ValueError("rescale observations")
    r.update(effect=delta, se=se, df=df, standardized_by=denom)
    if not se or unresolved:
        return dict(r, p=None, ci=None, standardized=None,
                    warning="degenerate or unresolved variance; inference withheld")
    # Numerically invert the survival function and check its tail probability.
    # Older library quantile approximations may miss even for ordinary fractional df.
    from scipy.optimize import brentq
    tail=alpha/2
    if not 0 < tail < .5:raise ValueError("confidence level beyond working precision")
    limit=float(stats.t.isf(tail,df))
    if not math.isfinite(limit):raise ArithmeticError("critical value out of bounds")
    q=brentq(lambda z: float(stats.t.sf(z,df))-tail,0.,max(1.,2*limit),xtol=1e-14)
    if not math.isclose(float(stats.t.sf(q,df)),tail,rel_tol=1e-10):
        raise ArithmeticError("unresolved tail probability")
    h = q * se
    t = delta/se
    if not all(map(math.isfinite, [t, delta-h, delta+h])):
        raise ValueError("rescale observations or change confidence level")
    r.update(t=t, ci=[delta-h, delta+h], p=float(2*stats.t.sf(abs(t), df)),
             standardized=delta/scale)
    # Reference on the same stable moments; independently test raw samples in validation.
    ref = stats.ttest_1samp(a-b, 0) if paired else stats.ttest_ind_from_stats(
        delta, aa["sd"], len(a), 0., bb["sd"], len(b), equal_var=False)
    if not np.isclose(ref.pvalue, r["p"], rtol=1e-8, atol=1e-14):
        raise ArithmeticError("disagreement with SciPy; inspect precision")
    return r


def holm(ps):
    p = np.asarray(ps, float)
    if (p.ndim != 1 or not len(p) or not np.isfinite(p).all()
            or np.any((p < 0) | (p > 1))):
        raise ValueError("complete p family required")
    idx = np.argsort(p)
    adj = np.empty_like(p)
    adj[idx] = np.minimum(1, np.maximum.accumulate(p[idx] * np.arange(len(p), 0, -1)))
    return adj.tolist()


def matched(left, right, keys, value, missing=(None, ""), alpha=0.05):
    """Supply pseudonymous unit keys. Output order is stable under input permutation."""
    if (not isinstance(keys, (list, tuple)) or not keys or len(set(keys)) != len(keys)
            or value in keys or not 0 < alpha < 1):
        raise ValueError("check identifiers and alpha")
    types = set()

    def index(rows):
        by = {}
        for r in rows:
            k = tuple(r[c] for c in keys)
            if any(type(x) not in (str, int) or not str(x).strip() for x in k) or k in by:
                raise ValueError("require unique nonblank integer or text keys")
            types.add(tuple(map(type, k)))
            by[k] = r[value]
        return by

    is_missing = missing_test(missing)
    a, b = index(left), index(right)
    if len(types) > 1:
        raise ValueError("key types differ; confirm dictionary before conversion")
    err = dict(only_left=sorted(a.keys()-b.keys()), only_right=sorted(b.keys()-a.keys()),
               missing_value=[])
    pairs = []
    for k in sorted(a.keys() & b.keys()):
        x, y = a[k], b[k]
        if is_missing(x) or is_missing(y):
            err["missing_value"].append(k)
            continue
        if not np.isfinite([real(x), real(y)]).all():
            raise ValueError("declare missing or invalid entries before pairing")
        pairs.append((k, float(x), float(y)))
    result = (contrast([r[1] for r in pairs], [r[2] for r in pairs], True, alpha)
              if len(pairs) >= 2 else None)
    return dict(keys=keys, excluded=err, n_pairs=len(pairs), pairs=pairs, estimate=result,
                warning=None if result else "fewer than two complete pairs")


def family(groups, comparisons=None, alpha=0.05):
    """Independent groups only. Keep the complete planned family, even on failure."""
    if comparisons is None:
        comparisons = list(itertools.combinations(groups, 2))
    if not comparisons or not 0 < alpha < 1:
        raise ValueError("specify comparisons and alpha")
    rows, seen = [], set()
    for pair in comparisons:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("require ordered pairs of group labels")
        a, b = pair
        key = frozenset([a, b])
        if len(key) != 2 or key in seen:
            raise ValueError("duplicate or reversed contrast")
        seen.add(key)
        x, y = groups.get(a, ()), groups.get(b, ())
        if min(len(x), len(y)) < 2:
            r = dict(p=None, ci=None, warning="fewer than two units")
        else:
            try:
                r = contrast(x, y, alpha=alpha)
            except (ValueError, ArithmeticError) as exc:
                # Keep planned contrasts and valid raw results. No adjusted decisions.
                r = dict(p=None, ci=None, warning=f"unavailable: {type(exc).__name__}: {exc}")
        rows.append(dict(left=a, right=b, estimate=r, p_holm=None, reject_holm=None))
    ps = [r["estimate"]["p"] for r in rows]
    complete = None not in ps
    if complete:
        for row, p in zip(rows, holm(ps)):
            row.update(p_holm=p, reject_holm=p <= alpha)
    return dict(m=len(rows), alpha=alpha, rows=rows, intervals="marginal two-sided",
                status="complete" if complete else "withheld: incomplete family")
