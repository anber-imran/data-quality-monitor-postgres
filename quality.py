"""Pure validation rules for full assessment snapshots."""
import csv
import io
import statistics
from collections import Counter
from datetime import datetime, timezone

FIELDS = ["attempt_id", "learner_id", "score", "submitted_at"]
POLICY = dict(max_age_minutes=60, history=5, warmup=3, min_scores=10,
              mean_shift_points=15, volume_fraction=0.30)


def parse_time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("timezone required")
    return stamp.astimezone(timezone.utc)


def inspect(raw, now, history):
    """Return a report and classified rows. History is newest accepted first."""
    alerts, classified = [], []
    try:
        if b"\x00" in raw:
            raise csv.Error("NUL byte")
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if next(reader, None) != FIELDS:
            alerts.append("schema")
            rows = []
        else:
            rows = [[cell.strip() for cell in row] for row in reader]
    except (csv.Error, UnicodeError):
        rows = []
        alerts.append("unreadable")
    if not rows and not alerts:
        alerts.append("empty")

    ids = Counter(row[0].strip() for row in rows if row)
    scores, times = [], []
    for number, row in enumerate(rows, 2):
        errors = []
        if len(row) != len(FIELDS):
            errors.append("column_count")
        else:
            attempt, learner, score, submitted = map(str.strip, row)
            if any(not item or not item.isprintable() or len(item) > 128
                   for item in (attempt, learner)):
                errors.append("identifier")
            if attempt and ids[attempt] > 1:
                errors.append("duplicate_id")
            if not (score.isascii() and score.isdigit() and len(score) <= 3 and int(score) <= 100):
                errors.append("score")
            try:
                stamp = parse_time(submitted)
                if stamp > now:
                    errors.append("future_time")
            except (ValueError, OverflowError):
                errors.append("timestamp")
            if not errors:
                row[3] = stamp.isoformat()
                scores.append(int(score))
                times.append(stamp)
        classified.append((number, row, errors))

    if len(rows) != len(scores):
        alerts.append("invalid_rows")
    latest = max(times) if times else None
    if latest and (now - latest).total_seconds() > POLICY["max_age_minutes"] * 60:
        alerts.append("stale")
    mean = statistics.mean(scores) if scores else None
    reference = history[:POLICY["history"]]
    baseline = {}
    if len(reference) >= POLICY["warmup"]:
        volume = statistics.median(h["total"] for h in reference)
        baseline["total"] = volume
        if abs(len(rows) - volume) > POLICY["volume_fraction"] * volume:
            alerts.append("volume")
        means = [h["mean"] for h in reference if h["total"] >= POLICY["min_scores"]]
        if len(means) >= POLICY["warmup"] and len(scores) >= POLICY["min_scores"]:
            center = statistics.median(means)
            baseline["mean"] = center
            if abs(mean - center) >= POLICY["mean_shift_points"]:
                alerts.append("mean_shift")
    return dict(total=len(rows), rejected=len(rows) - len(scores), mean=mean,
                latest=latest.isoformat() if latest else None, alerts=alerts,
                baseline=baseline, reasons=dict(Counter(e for _, _, es in classified for e in es)),
                policy=POLICY.copy()), classified
