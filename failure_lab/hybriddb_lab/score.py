"""What was really true, what each policy decided, and whether that was right. No database needed."""

MARGIN = 0.10          # slower or faster by less than this counts as no difference


def label(without_ms: float, with_ms: float) -> str:
    ratio = with_ms / without_ms
    if ratio <= 1 - MARGIN:
        return "helps"
    if ratio >= 1 + MARGIN:
        return "hurts"
    return "no difference"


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
    if keeps:
        return "right" if truth == "helps" else "kept a useless or harmful index"
    return "missed a helpful index" if truth == "helps" else "right"


def judged(record: dict, policy: str) -> str:
    """HybridDB may keep a smaller index than was suggested, so it is judged on what it really kept."""
    keeps = record["decisions"][policy]
    own = keeps and policy in ("rehearse only", "rehearse and watch")
    truth = record.get("truth_tried", record["truth"]) if own else record["truth"]
    return outcome(keeps, truth["label"])


def summarize(records: list[dict]) -> str:
    records = [r for r in records if r.get("candidate")]
    if not records:
        return "No suggestion was tried."
    lines = [f"{'case':<14}{'run':>4}  {'truth':<14}{'time with/without':>18}  {'rehearsal':<10}{'live':<10}"]
    for r in records:
        t = r["truth"]
        lines.append(f"{r['case']:<14}{r['run']:>4}  {t['label']:<14}{t['with_ms'] / t['without_ms']:>18.2f}  "
                     f"{r['verdict'] or '-':<10}{r['live'] or '-':<10}")
    lines.append(f"\n{'policy':<22}{'right':>7}{'kept bad':>10}{'missed':>8}")
    for policy in records[0]["decisions"]:
        results = [judged(r, policy) for r in records]
        lines.append(f"{policy:<22}{results.count('right'):>7}"
                     f"{results.count('kept a useless or harmful index'):>10}"
                     f"{results.count('missed a helpful index'):>8}")
    return "\n".join(lines)
