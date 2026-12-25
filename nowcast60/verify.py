"""Paired forecasts versus subsequent on-site readings. No retrospective refitting."""

import json
from collections import defaultdict
from statistics import mean

from .common import HOUR, MIN, parse, stamp

TABLE = """CREATE TABLE IF NOT EXISTS comparisons_v2 (
 target TEXT, issued TEXT, lead_band INTEGER, variable TEXT, method TEXT,
 raw REAL, estimate REAL, PRIMARY KEY(target,lead_band,variable,method))"""


def remember(db, report):
    db.execute(TABLE)
    issued = parse(report["issued_at"])
    for row in report["feeds"]["model"].get("rows", []):
        at = parse(row["sample_end"])
        lead = (at - issued) / MIN
        if not 0 < lead <= 60:
            continue
        band = 15 * int((lead - 1e-9) // 15 + 1)
        for key in ("temp_c", "wind_mps", "gust_mps"):
            if row.get(key) is None or (key == "gust_mps" and lead < 15):
                continue
            for method in ("trial", "local"):
                value = row.get(method + "_" + key)
                if value is None:
                    continue
                db.execute(
                    "INSERT OR IGNORE INTO comparisons_v2 VALUES (?,?,?,?,?,?,?)",
                    (stamp(at), stamp(issued), band, key, method, row[key], value),
                )


def skill(db, now):
    """Each method is compared to the simultaneous raw forecast on identical cases."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='comparisons_v2'"
    ).fetchone():
        return []
    grouped = defaultdict(list)
    for at, band, key, method, raw, estimate, record in db.execute(
        """
        SELECT c.target,c.lead_band,c.variable,c.method,c.raw,c.estimate,o.record
        FROM comparisons_v2 c JOIN observations o ON o.at=c.target
        WHERE c.target BETWEEN ? AND ? AND c.issued<c.target
        ORDER BY c.target
        """,
        (stamp(now - 90 * 24 * HOUR), stamp(now)),
    ):
        observation = json.loads(record).get(key)
        if observation is not None:
            grouped[band, key, method].append(
                (at[:10], abs(raw - observation), abs(estimate - observation))
            )
    output = []
    for (band, key, method), rows in sorted(grouped.items()):
        raw = mean(x for _, x, y in rows)
        candidate = mean(y for _, x, y in rows)
        output.append(
            dict(
                lead_min_exclusive=band - 15,
                lead_min_inclusive=band,
                variable=key,
                method=method,
                pairs=len(rows),
                days=len({t for t, _, _ in rows}),
                raw_mae=round(raw, 3),
                estimate_mae=round(candidate, 3),
                error_reduction=round(raw - candidate, 3),
            )
        )
    return output
