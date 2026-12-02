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

# ---- Final score: exam marks combined with the integrity penalty ----
PENALTY_PER_POINT = 0.5   # each risk point removes this many percentage points
MAX_PENALTY = 50          # the penalty never exceeds this
CLEAR_AT = 50             # final score at or above this: suggest "cleared"
FOLLOWUP_AT = 30          # at or above this: suggest "follow-up", below: "confirmed"


def final_score(percent, risk_points):
    penalty = min(risk_points * PENALTY_PER_POINT, MAX_PENALTY)
    return {
        "percent": percent,
        "penalty": round(penalty, 1),
        "final": round(max(0, percent - penalty), 1),
    }


def suggest(final, risk_level):
    if final >= CLEAR_AT:
        suggestion = "cleared"
    elif final >= FOLLOWUP_AT:
        suggestion = "followup"
    else:
        suggestion = "confirmed"
    if risk_level == "High" and suggestion == "cleared":
        suggestion = "followup"
    return suggestion

def stage(score):
    """0 normal, 1 warning, 2 final warning, 3 suspend. Based on a share of SUSPEND_AT."""
    if SUSPEND_AT is None:
        return 0
    if score >= SUSPEND_AT:
        return 3
    if score >= SUSPEND_AT * 0.75:
        return 2
    if score >= SUSPEND_AT * 0.5:
        return 1
    return 0