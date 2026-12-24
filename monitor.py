"""Run a snapshot gate, replay the demo or serve monitoring reports."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from quality import FIELDS, POLICY, inspect, parse_time

ROOT = Path(__file__).parent


def connect():
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"])


def initialize(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(910274)")
        db.execute((ROOT / "schema.sql").read_text(encoding="utf8"))


def scan(db, feed, batch, raw, now=None):
    from psycopg.types.json import Jsonb
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value) for value in (feed, batch)):
        raise ValueError("Invalid feed or batch name")
    fingerprint = hashlib.sha256(raw).hexdigest()
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 31))", (feed,))
        existing = db.execute("SELECT fingerprint, report FROM scans WHERE feed=%s AND batch=%s",
                              (feed, batch)).fetchone()
        if existing:
            if existing[0] != fingerprint:
                raise ValueError("Batch already exists with different content")
            return existing[1]
        history = db.execute("""SELECT report FROM scans WHERE feed=%s AND accepted
                                ORDER BY id DESC LIMIT %s""", (feed, POLICY["history"]))
        now = now or datetime.now(timezone.utc)
        report, rows = inspect(raw, now, [r[0] for r in history])
        scan_id = db.execute("""INSERT INTO scans(feed,batch,fingerprint,checked_at,report)
                               VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                             (feed, batch, fingerprint, now, Jsonb(report))).fetchone()[0]
        with db.cursor() as cursor:
            cursor.executemany("INSERT INTO records VALUES (%s,%s,%s,%s)",
                               [(scan_id, i, Jsonb(row), errors) for i, row, errors in rows])
        return report


def sample(now, mean=80, broken=False, count=20):
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(FIELDS)
    for i in range(count):
        out.writerow([f"A{i if not broken or i != 1 else 0}", f"L{i}",
                      120 if broken and i == 2 else mean + (i % 2 * 2 - 1),
                      (now - timedelta(seconds=i)).isoformat()])
    return buf.getvalue().encode()


def demo(db):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    prefix = now.strftime("%Y%m%dT%H%M%S")
    cases = [("baseline-1", 79), ("baseline-2", 80), ("baseline-3", 81),
             ("bad-export", 80), ("grading-bug", 41), ("recovery", 80)]
    for i, (name, mean) in enumerate(cases):
        at = now - timedelta(minutes=5-i)
        result = scan(db, "quiz-demo", prefix + "-" + name,
                      sample(at, mean, name == "bad-export"), at)
        print(name, result["alerts"] or "accepted")


def reports(db):
    rows = db.execute("""SELECT feed, batch, checked_at, report, accepted
                         FROM scans ORDER BY id DESC LIMIT 100""")
    now = datetime.now(timezone.utc)
    return [dict(report, feed=feed, batch=batch, checked_at=at.isoformat(), accepted=ok,
                 expired=not report["latest"] or
                 (now - parse_time(report["latest"])).total_seconds() > 60 * report["policy"]["max_age_minutes"])
            for feed, batch, at, report, ok in rows]


def serve():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                data = (ROOT / "index.html").read_bytes()
                mime = "text/html"
            elif self.path == "/reports":
                with connect() as db:
                    data = json.dumps(reports(db)).encode()
                mime = "application/json"
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    ThreadingHTTPServer(("0.0.0.0", 8081), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["scan", "demo", "serve", "report"])
    parser.add_argument("--feed")
    parser.add_argument("--batch")
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    with connect() as db:
        initialize(db)
        if args.command == "scan":
            if not (args.feed and args.batch and args.file):
                parser.error("scan requires --feed, --batch and --file")
            result = scan(db, args.feed, args.batch, args.file.read_bytes())
            print(json.dumps(result, indent=2))
        elif args.command == "demo":
            demo(db)
        elif args.command == "report":
            print(json.dumps(reports(db), indent=2))
    if args.command == "serve":
        serve()
    if args.command == "scan" and result["alerts"]:
        raise SystemExit(2)
