"""What was really true, what each policy decided, and whether that was right. No database needed."""
import random
import statistics

MARGIN = 0.10          # slower or faster by less than this counts as no difference


def interval(ratios: list[float], samples: int = 4000) -> tuple[float, float, float]:
    """The median of the paired ratios, with a 95% bootstrap interval around it. Repeatable."""
    rng = random.Random(0)
    medians = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(samples))
    return statistics.median(ratios), medians[int(samples * 0.025)], medians[int(samples * 0.975) - 1]


def label(low: float, high: float) -> str:
    """A label only where the whole interval agrees on it."""
    if high <= 1 - MARGIN:
        return "helps"
    if low >= 1 + MARGIN:
        return "hurts"
    if low > 1 - MARGIN and high < 1 + MARGIN:
        return "no difference"
    return "unclear"


def decisions(verdict: str | None, live: str | None) -> dict:
    """True means the policy leaves the index in place."""
    verified = verdict == "verified"
    return {
        "do nothing": False,
        "apply directly": True,
        "rehearse only": verified,
        # A change still being watched has not been removed, so the index is there.
        "rehearse and watch": verified and live in ("kept", "watching"),
    }


def outcome(keeps: bool, truth: str) -> str:
    if truth == "unclear":
        return "unclear"          # the timing cannot say, so nobody is right or wrong
    if keeps:
        return "right" if truth == "helps" else "kept a useless or harmful index"
    return "missed a helpful index" if truth == "helps" else "right"


def judged(record: dict, policy: str) -> str:
    """HybridDB may keep a smaller index than was suggested, so it is judged on what it really kept."""
    keeps = record["decisions"][policy]
    truth = record["truth"]
    if keeps and policy == "rehearse only":
        truth = record.get("truth_tried", truth)
    elif keeps and policy == "rehearse and watch":
        truth = record.get("truth_full", record.get("truth_tried", truth))
    return outcome(keeps, truth["label"])


def summarize(records: list[dict]) -> str:
    records = [r for r in records if r.get("candidate")]
    if not records:
        return "No suggestion was tried."
    lines = [f"{'case':<14}{'run':>4}  {'truth':<14}{'with/without (95%)':<22}{'rehearsal':<10}{'live':<10}"]
    for r in records:
        t = r["truth"]
        span = f"{t['ratio']:.2f} ({t['low']:.2f}-{t['high']:.2f})"
        lines.append(f"{r['case']:<14}{r['run']:>4}  {t['label']:<14}{span:<22}"
                     f"{r['verdict'] or '-':<10}{r['live'] or '-':<10}")
    lines.append(f"\n{'policy':<22}{'right':>7}{'kept bad':>10}{'missed':>8}{'unclear':>9}")
    for policy in records[0]["decisions"]:
        results = [judged(r, policy) for r in records]
        lines.append(f"{policy:<22}{results.count('right'):>7}"
                     f"{results.count('kept a useless or harmful index'):>10}"
                     f"{results.count('missed a helpful index'):>8}{results.count('unclear'):>9}")
    return "\n".join(lines)
