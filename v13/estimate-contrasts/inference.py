"""Statistics on exact input fractions. Only dimensionless or centered results need floats."""
import math
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as R
from functools import lru_cache

try:
    import scipy
    from scipy.stats import f, t, shapiro
except ImportError:
    scipy = None

BACKEND = "scipy " + scipy.__version__ if scipy else "stdlib incomplete beta"


def _beta_fraction(a, b, x):
    # Modified Lentz iteration for the incomplete beta continued fraction.
    def nonzero(v):
        return v if abs(v) > 1e-290 else math.copysign(1e-290, v)

    c, d = 1.0, 1 / nonzero(1 - (a + b) * x / (a + 1))
    h = d
    for i in range(1, 10001):
        j = a + 2 * i
        for u in (i * (b - i) * x / ((j - 1) * j),
                  -(a + i) * (a + b + i) * x / (j * (j + 1))):
            d = 1 / nonzero(1 + u * d)
            c = nonzero(1 + u / c)
            scale = c * d
            h *= scale
        if abs(scale - 1) < 3e-15:
            return h
    raise ArithmeticError("不完全 beta 连分式未收敛")


def ibeta(a, b, x):
    if x <= 0 or x >= 1:
        return float(x >= 1)
    factor = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                      + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return factor * _beta_fraction(a, b, x) / a
    return 1 - factor * _beta_fraction(b, a, 1 - x) / b


def t_tail(z, df):
    if abs(z) > 1e150:
        # x = df / (df + z²) can underflow even with a representable Cauchy tail.
        # For x << machine precision, I_x(a, 1/2) = x^a / (a B(a, 1/2)) * (1 + O(x)).
        a = df / 2
        return math.exp(a*(math.log(df)-2*math.log(abs(z))) +
                        math.lgamma(a+.5)-math.lgamma(a+1)-math.lgamma(.5))
    if scipy:
        return float(2 * t.sf(abs(z), df))
    return ibeta(df / 2, .5, df / (df + z * z))


@lru_cache(maxsize=256)
def critical(alpha, df):
    if scipy:
        return float(t.isf(alpha / 2, df))
    lo, hi = 0., 1.
    while t_tail(hi, df) > alpha:
        hi *= 2
    for _ in range(90):
        mid = (lo + hi) / 2
        if t_tail(mid, df) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def small(value):
    result = float(value)
    if not math.isfinite(result) or (abs(result) < sys.float_info.min and value):
        raise ArithmeticError("统计量超出正规双精度范围，可先依据字典换算单位")
    return result


def root(x):
    with localcontext() as ctx:
        ctx.prec = 40
        return small((Decimal(x.numerator) / x.denominator).sqrt())


def exact(x, digits=35):
    # Use sufficient precision for terminating input decimals and narrow intervals.
    n, den = x.numerator, x.denominator
    two = (den & -den).bit_length() - 1
    other, five = den >> two, 0
    while other % 5 == 0:
        other //= 5
        five += 1
    with localcontext() as ctx:
        digits_n = len(str(abs(n)))
        ctx.prec = max(digits, digits_n + 12, digits_n + max(two, five) if other == 1 else 0)
        return str(Decimal(n) / den)


def location(x, digits=35):
    if x.denominator == 1:
        return x.numerator
    return Decimal(exact(x, digits))


def interval(d, width, threshold):
    """Subtract the exact threshold before comparing to the numerical t half-width."""
    if not math.isfinite(width) or width < sys.float_info.min:
        raise ArithmeticError("置信区间半宽不可表示，请按字典适当换算单位")
    h = R(Decimal(str(width)))
    digits = max(35, Decimal(exact(d)).adjusted() - Decimal(str(width)).adjusted() + 22)
    effect = location(d, digits)
    bounds = [location(d - h, digits), location(d + h, digits)]
    detail = dict(effect=effect, ci=bounds, half_width=width)
    if threshold is not None:
        limit = R(threshold)
        distance = abs(d) - limit
        # Reserve a guard band for the t quantile and square root, not for the baseline.
        guard = h / 10**9
        if distance > h + guard:
            relation = "beyond"
        elif distance < -h - guard:
            relation = "inside"
        elif abs(distance) < h - guard:
            relation = "crosses"
        else:
            relation = "boundary"
        detail.update(threshold_relation=relation, magnitude_minus_threshold=exact(distance))
    if abs(d) >= 10**5 * h:
        # Clients reading all JSON numbers as binary64 can still reconstruct this interval.
        detail["local"] = dict(origin=str(effect), origin_fraction=str(d),
                               effect=0, ci=[-width, width], ci_decimal=list(map(str, bounds)))
        if threshold is not None:
            offset = (limit if d >= 0 else -limit) - d
            detail["local"]["signed_threshold_offset"] = exact(offset)
    return detail


def describe(rows):
    """Each sample row is (trace index or pair index, exact value)."""
    n = len(rows)
    stats = dict(n=n, mean=None, sd=None, median=None, q1=None, q3=None, min=None,
                 max=None, iqr=None, outliers=[], skewness=None, shapiro_p=None)
    warnings = stats["warnings"] = []
    if not n:
        warnings.append("无分析值")
        return stats, None, None
    x = sorted(v for _, v in rows)
    mean = sum(x, R()) / n
    centered = [v - mean for v in x]
    var = sum(v * v for v in centered) / (n - 1) if n > 1 else None

    def q(j):
        pos, remainder = divmod((n - 1) * j, 4)
        return x[pos] + (x[min(pos + 1, n - 1)] - x[pos]) * R(remainder, 4)

    q1, median, q3 = (q(j) for j in range(1, 4))
    iqr = q3 - q1
    lower, upper = q1 - 3 * iqr / 2, q3 + 3 * iqr / 2
    locations = dict(mean=mean, median=median, q1=q1, q3=q3, min=x[0], max=x[-1])
    stats.update({k: location(v) for k, v in locations.items()})
    stats["decimal"] = {k: exact(v) for k, v in locations.items()}
    stats.update(sd=root(var) if var is not None else None, iqr=location(iqr),
                 outliers=[idx for idx, v in rows if not lower <= v <= upper])
    if n < 2:
        warnings.append("样本不足两例")
    elif n < 10:
        warnings.append("小样本，对偏态和尾部敏感")
    if var == 0:
        warnings.append("样本方差为零")
    if stats["outliers"]:
        warnings.append(f"四分位距规则标记 {len(stats['outliers'])} 项，全部保留")
    if n >= 3 and var:
        z = [small(v) / stats["sd"] for v in centered]
        g = n / ((n - 1) * (n - 2)) * math.fsum(v**3 for v in z)
        stats["skewness"] = g
        if abs(g) >= 1:
            warnings.append("绝对偏度至少 1")
        if scipy and n <= 5000:
            # Preserve the supplied measurement scale when floating conversion
            # is faithful. Extreme offsets can otherwise erase real variation.
            raw = [float(v) for v in x]
            stable = (all(math.isfinite(v) for v in raw)
                      and max(map(abs, raw)) < 1e29 and stats["sd"] > 1e-18
                      and max(map(abs, raw)) <= 1000 * stats["sd"]
                      and len(set(x)) == len(set(raw)))
            p = float(shapiro(raw if stable else z).pvalue)
            stats["shapiro_input"] = "raw" if stable else "centered and scaled"
            if math.isfinite(p):
                stats["shapiro_p"] = p
                if p < .05:
                    warnings.append("正态诊断有偏离信号")
    return stats, mean, var


def omnibus(samples):
    # Exact weighted means and variances avoid cancellation on high-offset data.
    k = len(samples)
    out = dict(method="Welch ANOVA", F=None, df1=k - 1, df2=None, p=None)
    if any(not var for _, _, var in samples):
        return dict(out, reason="Welch 总体检验要求每组 n≥2 且样本方差为正")
    weights = [R(s["n"]) / var for s, _, var in samples]
    w = sum(weights)
    mu = sum(v * m for v, (_, m, _) in zip(weights, samples)) / w
    a = sum(v * (m - mu)**2 for v, (_, m, _) in zip(weights, samples)) / (k - 1)
    b = sum((1 - v / w)**2 / (s["n"] - 1) for v, (s, _, _) in zip(weights, samples))
    d1, d2 = k - 1, small((k * k - 1) / (3 * b))
    stat = small(a / (1 + 2 * (k - 2) * b / (k * k - 1)))
    p = (float(f.sf(stat, d1, d2)) if scipy else
         ibeta(d2 / 2, d1 / 2, d2 / (d2 + d1 * stat)))
    return dict(out, F=stat, df2=d2, p=p)


def contrast(left, right, samples, alpha, paired_diffs=None, threshold=None):
    (ls, lm, lv), (rs, rm, rv) = samples[left], samples[right]
    nl, nr = ls["n"], rs["n"]
    pair = paired_diffs is not None
    out = dict(left=left, right=right, n_left=nl, n_right=nr, effect=None, se=None,
               df=None, t=None, p=None, ci=None, p_holm=None, reject_holm=None,
               method="paired t" if pair else "Welch t")
    if pair:
        diagnostic, diff, var = describe(paired_diffs)
        out.update(differences=diagnostic, n_pairs=nl)
    if nl and nr:
        estimate = diff if pair else lm - rm
        out["effect"] = location(estimate)
    if min(nl, nr) < 2:
        return dict(out, reason="完整对数不足 2" if pair else "至少一组分析样本不足 2")
    if pair:
        if not var:
            return dict(out, reason="配对差值方差为零，无法估计非零标准误")
        se2, df = var / nl, float(nl - 1)
    else:
        a, b = lv / nl, rv / nr
        se2 = a + b
        if not se2:
            return dict(out, reason="两组方差均为零，无法估计非零标准误")
        df = small(se2**2 / (a*a / (nl - 1) + b*b / (nr - 1)))
    se = root(se2)
    z = small(estimate) / se
    width = critical(alpha, df) * se
    out.update(interval(estimate, width, threshold))
    return dict(out, se=se, df=df, t=z, p=t_tail(z, df))


def spread_test(group_rows):
    """One median-centred Levene diagnostic across the specified groups."""
    from statistics import median
    n = sum(map(len, group_rows))
    k = len(group_rows)
    info = dict(method="median Levene", df1=k-1, df2=n-k, F=None, p=None)
    if any(len(r) < 2 for r in group_rows):
        return dict(info, reason="方差诊断要求所有指定组各有至少两个分析值")
    cells = []
    for group in group_rows:
        centre = median(v for _, v in group)
        cells.append([abs(v-centre) for _, v in group])
    means = [sum(cell, R()) / len(cell) for cell in cells]
    grand = sum(map(sum, cells), R()) / n
    between = sum(len(row)*(m-grand)**2 for row,m in zip(cells, means))
    within = sum((x-m)**2 for row,m in zip(cells, means) for x in row)
    if not within:
        return dict(info, reason="组内绝对偏差没有变异，方差诊断未定义")
    score = small((n-k)*between/((k-1)*within))
    probability = (float(f.sf(score, k-1, n-k)) if scipy else
                   ibeta((n-k)/2, (k-1)/2, (n-k)/((n-k)+(k-1)*score)))
    if not 0 <= probability <= 1:
        raise ArithmeticError("方差诊断概率无效")
    return dict(info, F=score, p=probability)


def analyze(plan, rows, trace):
    groups, paired = plan["groups"], plan["design"] == "paired"
    alpha = plan["alpha"]
    by_group = {g: [] for g in groups}
    pairs = []
    if paired:
        keys = {}
        for row in rows:
            keys.setdefault(row["key"], {})[row["group"]] = row
        for index, entry in enumerate(keys.values(), 1):
            complete = all(g in entry and entry[g]["v"] is not None for g in groups)
            refs = []
            for g in groups:
                r = entry.get(g)
                if r and not complete and r["v"] is not None:
                    r["audit"]["status"] = "unpaired"
                refs.append(dict(group=g, record=r["index"] if r else None,
                                 status=r["audit"]["status"] if r else "absent"))
            trace["pairs"].append(dict(index=index, id=next(iter(entry.values()))["audit"]["id"],
                                       complete=complete, sides=refs))
            if complete:
                pairs.append((index, {g: entry[g]["v"] for g in groups}))
    for r in rows:
        if r["audit"]["status"] == "used":
            by_group[r["group"]].append((r["index"], r["v"]))
    samples = {g: describe(by_group[g]) for g in groups}
    for g, (s, _, _) in samples.items():
        statuses = [r["audit"]["status"] for r in rows if r["group"] == g]
        s.update(group=g, n_total=len(statuses), n_missing=statuses.count("missing"),
                 n_invalid=statuses.count("invalid"), n_unpaired=statuses.count("unpaired"),
                 n_valid=s["n"] + statuses.count("unpaired"))
        for idx in s["outliers"]:
            trace["records"][idx - 1]["outlier"] = True
    checks = plan.get("review", {})
    extra = {}
    if checks.get("dispersion"):
        extra["dispersion"] = spread_test(list(by_group.values()))
    with_overall = checks.get("omnibus", not paired and len(groups) >= 3)
    overall = omnibus(list(samples.values())) if with_overall else None
    comparisons = []
    for left, right in plan["comparisons"]:
        differences = [(i, v[left] - v[right]) for i, v in pairs] if paired else None
        comparisons.append(contrast(left, right, samples, alpha, differences, plan.get("threshold")))
        c = comparisons[-1]
        if checks.get("standardize"):
            c["standardization"] = "sd of paired differences" if paired else "sqrt((s1²+s2²)/2)"
            c["standardized"] = None
            if c["p"] is not None:
                if paired:
                    denom = c["differences"]["sd"]
                    estimate = sum((v for _, v in differences), R()) / len(differences)
                else:
                    _, lm, lv = samples[left]
                    _, rm, rv = samples[right]
                    denom = root((lv + rv) / 2)
                    estimate = lm - rm
                c["standardized"] = small(R(estimate) / R(denom))
    for test in [overall, extra.get("dispersion"), *comparisons]:
        if test and test["p"] == 0:
            test["p_underflow"] = True
            test["p_upper_bound"] = 1e-300
    done = all(c["p"] is not None for c in comparisons)
    if done:
        adjusted = 0.
        for i, c in enumerate(sorted(comparisons, key=lambda x: x["p"])):
            adjusted = min(1., max(adjusted, (len(comparisons) - i) * c["p"]))
            c.update(p_holm=adjusted, reject_holm=adjusted <= alpha)
    issues = [f"comparisons[{i}] {c['left']} − {c['right']} {c['reason']}"
              for i, c in enumerate(comparisons) if "reason" in c]
    if "dispersion" in extra and "reason" in extra["dispersion"]:
        issues.append(extra["dispersion"]["reason"])
    if checks.get("simultaneous") and done:
        m = len(comparisons)
        if alpha/m <= 0:
            raise ArithmeticError("校正后的尾概率过小")
        for c in comparisons:
            if paired:
                estimate = sum((v for _, v in differences), R()) / len(differences)
            else:
                estimate = samples[c["left"]][1] - samples[c["right"]][1]
            detail = interval(estimate, critical(alpha/m, c["df"]) * c["se"], None)
            c["simultaneous"] = dict(method="Bonferroni", m=m, alpha_each=alpha/m,
                                     ci=detail["ci"], half_width=detail["half_width"])
            if "local" in detail:
                c["simultaneous"]["local"] = detail["local"]
    if overall and "reason" in overall:
        issues.append("omnibus " + overall["reason"])
    return dict(design=plan["design"], metric=plan["metric"], unit=plan["unit"],
                alpha=alpha, threshold=plan.get("threshold"), ci_level=1-alpha,
                ci_type="two-sided marginal", adjustment="Holm" if done else None,
                groups=[s[0] for s in samples.values()], omnibus=overall,
                contrasts=comparisons, other_groups=trace["other_groups"],
                n_pairs=len(pairs) if paired else None, family_complete=done,
                family_size=len(comparisons), issues=issues, **extra)
