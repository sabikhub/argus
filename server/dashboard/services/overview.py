from collections import Counter

from django.db.models import Sum

from dashboard.services.durations import with_shares

TOTAL_FIELDS = ("productive_s", "unproductive_s", "neutral_s", "idle_s")


def day_totals(summaries):
    """Summed DailySummary seconds for an already-scoped, single-day queryset."""
    sums = summaries.aggregate(**{f: Sum(f) for f in TOTAL_FIELDS})
    return {f: sums[f] or 0 for f in TOTAL_FIELDS}


def merged_top_apps(summaries, limit=5):
    """Merge each summary's top_apps list ({"app", "seconds"}) into one ranking."""
    totals = Counter()
    for top in summaries.values_list("top_apps", flat=True):
        for item in top or []:
            totals[item["app"]] += int(item.get("seconds") or 0)
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return with_shares(ranked)


def recent_alerts(alerts, limit=10):
    return list(alerts.select_related("employee").order_by("-created_at")[:limit])


def team_snapshot(tiles, totals):
    """Count people once across sessions. Idle time is excluded from the active-time denominator."""
    from dashboard.services.presence import AWAY, IDLE, OFFLINE, ONLINE

    counts = Counter(tile.status for tile in tiles)
    active_seconds = totals["productive_s"] + totals["unproductive_s"] + totals["neutral_s"]
    return {
        "people": len(tiles),
        "connected": len(tiles) - counts[OFFLINE],
        "active": counts[ONLINE],
        "idle": counts[IDLE],
        "away": counts[AWAY],
        "offline": counts[OFFLINE],
        "productive_pct": round(totals["productive_s"] * 100 / active_seconds) if active_seconds else None,
    }
