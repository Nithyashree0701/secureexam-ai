CAP_PER_TYPE = 5      # each violation type counts at most this many times
MEDIUM_AT = 10
HIGH_AT = 25
SUSPEND_AT = 60       # set to None to disable automatic suspension


def level(score):
    if score >= HIGH_AT:
        return "High"
    if score >= MEDIUM_AT:
        return "Medium"
    return "Low"


def calculate(items):
    """items: list of (type, severity). Returns score, level and a per-type breakdown."""
    counts, severity = {}, {}
    for vtype, sev in items:
        counts[vtype] = counts.get(vtype, 0) + 1
        severity[vtype] = sev

    breakdown, total = [], 0
    for vtype, count in counts.items():
        points = min(count, CAP_PER_TYPE) * severity[vtype]
        total += points
        breakdown.append({"type": vtype, "count": count, "severity": severity[vtype], "points": points})

    breakdown.sort(key=lambda b: -b["points"])
    return {"score": total, "level": level(total), "breakdown": breakdown}