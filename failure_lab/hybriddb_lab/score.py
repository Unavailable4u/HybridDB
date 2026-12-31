"""What was really true, what each policy decided, and whether that was right. No database needed."""
import random
import statistics

MARGIN = 0.10          # slower or faster by less than this counts as no difference
SYSTEM_MARGIN = 0.20   # HybridDB itself asks for this much, so results are reported at both


def interval(ratios: list[float], samples: int = 4000) -> tuple[float, float, float]:
    """The median of the paired ratios, with a 95% bootstrap interval around it. Repeatable."""
    rng = random.Random(0)
    medians = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(samples))
    return statistics.median(ratios), medians[int(samples * 0.025)], medians[int(samples * 0.975) - 1]


def label(low: float, high: float, margin: float = MARGIN) -> str:
    """A label only where the whole interval agrees on it."""
    if high <= 1 - margin:
        return "helps"
    if low >= 1 + margin:
        return "hurts"
    if low > 1 - margin and high < 1 + margin:
        return "no difference"
    return "unclear"


def compare(without: list[float], with_index: list[float]) -> dict:
    """Timings taken in pairs, as ratios with their interval and label."""
    ratios = [after / before for before, after in zip(without, with_index)]
    ratio, low, high = interval(ratios)
    # The ends are kept fine, so a label worked out again from the record is the same label.
    return {"ratio": round(ratio, 3), "low": round(low, 6), "high": round(high, 6),
            "ratios": [round(r, 3) for r in ratios], "label": label(low, high)}


def decisions(verdict: str | None, live: str | None, alone: str | None = None,
              estimate: float | None = None) -> dict:
    """True means the policy leaves the index in place. "alone" is the live check's result without rehearsal,
    "estimate" the planner's cost with the index over without."""
    verified = verdict == "verified"
    # A change still being watched has not been removed, so the index is there.
    there = ("kept", "watching")
    result = {"do nothing": False, "apply directly": True}
    if estimate is not None:
        result["planner estimate"] = estimate <= 1 - SYSTEM_MARGIN
    result["rehearse only"] = verified
    if alone is not None:
        result["apply and watch"] = alone in there
    result["rehearse and watch"] = verified and live in there
    return result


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


def relabel(record: dict, margin: float) -> dict:
    """The same record, with its truths judged against another line."""
    changed = dict(record)
    for key in ("truth", "truth_tried", "truth_full"):
        if key in record:
            changed[key] = {**record[key], "label": label(record[key]["low"], record[key]["high"], margin)}
    return changed


RULES = (  # how a recorded reason begins, and the rule that wrote it
    ("no clear gain", "too little gain"),
    ("a query got slower", "a query got slower"),
    ("costs more on writes", "writes cost more"),
    ("queries ran but did not use", "index not used"),
    ("no replayed query used the index", "index not used"),
    ("not used once", "unused while written"),
)


def rule(reason: str) -> str:
    return next((name for start, name in RULES if reason.startswith(start)), "other")


def stops(records: list[dict]) -> dict:
    """What each rule of each check stopped, both checks looking at the suggested index on their own.

    An index swapped for a smaller one is not counted as stopped."""
    counts = {}
    for r in records:
        found = []
        if r["verdict"] == "rejected":
            found.append(("rehearsal", rule(r["rehearsal"])))
        if r.get("decisions", {}).get("planner estimate") is False:
            found.append(("planner", "too little gain"))
        if r.get("alone") == "removed":
            found.append(("live check", rule(r["alone_reason"])))
        for key in found:
            row = counts.setdefault(key, {"rightly": 0, "wrongly": 0, "unclear": 0})
            truth = r["truth"]["label"]
            row["unclear" if truth == "unclear" else "wrongly" if truth == "helps" else "rightly"] += 1
    return counts


def built_for_nothing(record: dict, policy: str) -> bool:
    """The policy built an index on the real database that did no good, whether or not it removed it later."""
    if policy == "do nothing":
        return False
    truth = record["truth"]
    if policy.startswith("rehearse"):
        if not record["decisions"]["rehearse only"]:
            return False
        truth = record.get("truth_tried", truth)
    elif policy == "planner estimate" and not record["decisions"][policy]:
        return False
    return truth["label"] in ("hurts", "no difference")


def second_cell(truth: dict) -> str:
    """The second way of timing, where it was recorded. A star marks a different label from the first."""
    other = truth.get("back_to_back")
    if not other:
        return "-"
    return f"{other['ratio']:.2f}" + (" *" if other["label"] != truth["label"] else "")


def policy_table(records: list[dict]) -> list[str]:
    lines = [f"{'policy':<22}{'right':>7}{'kept bad':>10}{'missed':>8}{'unclear':>9}{'built for nothing':>19}"]
    for policy in records[0]["decisions"]:
        results = [judged(r, policy) for r in records]
        lines.append(f"{policy:<22}{results.count('right'):>7}"
                     f"{results.count('kept a useless or harmful index'):>10}"
                     f"{results.count('missed a helpful index'):>8}{results.count('unclear'):>9}"
                     f"{sum(built_for_nothing(r, policy) for r in records):>19}")
    return lines


def summarize(records: list[dict]) -> str:
    records = [r for r in records if r.get("candidate")]
    if not records:
        return "No suggestion was tried."
    wide = max(14, max(len(r["case"]) for r in records) + 2)
    lines = [f"{'case':<{wide}}{'run':>4}  {'truth':<14}{'with/without (95%)':<22}{'planner':<8}{'rehearsal':<11}"
             f"{'live':<10}{'live alone':<12}{'back to back':<14}"]
    for r in records:
        t = r["truth"]
        span = f"{t['ratio']:.2f} ({t['low']:.2f}-{t['high']:.2f})"
        planner = {True: "keep", False: "no", None: "-"}[r.get("decisions", {}).get("planner estimate")]
        lines.append(f"{r['case']:<{wide}}{r['run']:>4}  {t['label']:<14}{span:<22}{planner:<8}"
                     f"{r['verdict'] or '-':<11}{r['live'] or '-':<10}{r.get('alone') or '-':<12}"
                     f"{second_cell(t):<14}")
    for margin in (MARGIN, SYSTEM_MARGIN):
        lines.append(f"\n\"Helps\" from {margin:.0%} faster:")
        # At its own line a record keeps its label: older records hold rounded ends that can tip one over.
        lines += policy_table(records if margin == MARGIN else [relabel(r, margin) for r in records])
    real = sum("real values" in r.get("rehearsal", "") for r in records)
    lines.append(f"\nRehearsals that replayed the application's real values: {real} of {len(records)}.")
    if any("back_to_back" in r["truth"] for r in records):
        lines.append("\nScores time the traffic with the application's gaps. A star: back to back, the label would differ.")
    stopped = stops(records)
    if stopped:
        lines.append(f"\nWhat each rule stopped (line at {MARGIN:.0%}):")
        lines.append(f"{'check':<12}{'rule':<22}{'rightly':>8}{'wrongly':>9}{'unclear':>9}")
        for (check, name), row in sorted(stopped.items()):
            lines.append(f"{check:<12}{name:<22}{row['rightly']:>8}{row['wrongly']:>9}{row['unclear']:>9}")
    return "\n".join(lines)


def gap_table(records: list[dict]) -> str:
    """How much of the time the index takes, at each gap the application might leave between statements."""
    found = {}
    for r in records:
        if r.get("study") == "gap" and "truth" in r:
            found.setdefault((r["case"], r["gap_ms"]), []).append(r["truth"])
    if not found:
        return "Nothing was measured."
    wide = max(14, max(len(case) for case, _ in found) + 2)
    lines = [f"{'case':<{wide}}{'gap ms':>7}{'ms without':>12}{'ms with':>9}   share with the index, run by run"]
    for (case, gap), truths in sorted(found.items()):
        per = [sum(t[key] / t["statements"] for t in truths) / len(truths) for key in ("without_ms", "with_ms")]
        lines.append(f"{case:<{wide}}{gap:>7}{per[0]:>12.2f}{per[1]:>9.2f}   "
                     + "  ".join(f"{t['ratio']:.2f}" for t in truths))
    return "\n".join(lines)
