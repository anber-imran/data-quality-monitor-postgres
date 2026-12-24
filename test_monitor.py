import os
import unittest
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from monitor import connect, initialize, inspect, sample, scan, reports

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
HISTORY = [{"total": 20, "mean": x} for x in (79, 80, 81)]


class Rules(unittest.TestCase):
    def test_unreadable(self):
        for raw in [b"\xff", b"\x00", b'"broken']:
            self.assertEqual(inspect(raw, NOW, [])[0]["alerts"], ["unreadable"])

    def test_header(self):
        self.assertEqual(inspect(b"x,y", NOW, [])[0]["alerts"], ["schema"])
        self.assertEqual(inspect(sample(NOW, count=0), NOW, [])[0]["alerts"], ["empty"])

    def test_quarantine(self):
        report, _ = inspect(sample(NOW, broken=True), NOW, HISTORY)
        self.assertEqual(report["rejected"], 3)
        self.assertEqual(report["reasons"], {"duplicate_id": 2, "score": 1})

    def test_shift_boundary_and_warmup(self):
        raw = sample(NOW, 65)
        self.assertEqual(inspect(raw, NOW, HISTORY)[0]["alerts"], ["mean_shift"])
        self.assertEqual(inspect(raw, NOW, HISTORY[:2])[0]["alerts"], [])

    def test_age(self):
        for minutes, expected in [(60, []), (61, ["stale"])]:
            data = sample(NOW - timedelta(minutes=minutes))
            self.assertEqual(inspect(data, NOW, [])[0]["alerts"], expected)

    def test_volume(self):
        for count, expected in [(14, []), (13, ["volume"]), (27, ["volume"])]:
            self.assertEqual(inspect(sample(NOW, count=count), NOW, HISTORY)[0]["alerts"], expected)

    def test_invalid_fields(self):
        raw = sample(NOW, count=0) + b",,NaN,missing\nwrong,width\n"
        report, rows = inspect(raw, NOW, [])
        self.assertEqual(report["rejected"], 2)
        self.assertEqual(rows[0][2], ["identifier", "score", "timestamp"])
        self.assertEqual(rows[1][2], ["column_count"])

    def test_future(self):
        report, _ = inspect(sample(NOW + timedelta(seconds=1)), NOW, [])
        self.assertEqual(report["reasons"], {"future_time": 1})


@unittest.skipUnless(os.getenv("RUN_DB_TESTS") == "1", "requires disposable PostgreSQL")
class Database(unittest.TestCase):
    def test_gate_and_recovery(self):
        with connect() as db, db.transaction(force_rollback=True):
            db.execute("CREATE SCHEMA t_" + (suffix := uuid4().hex))
            db.execute("SET LOCAL search_path TO t_" + suffix)
            initialize(db)
            now = datetime.now(timezone.utc)
            for i in range(3):
                scan(db, "quiz", str(i), sample(now), now)
            scan(db, "quiz", "bad", sample(now, broken=True), now)
            self.assertEqual(db.execute("SELECT count(*) FROM quarantine").fetchone()[0], 3)
            report = scan(db, "quiz", "shift", sample(now, 41), now)
            self.assertEqual(report["alerts"], ["mean_shift"])
            self.assertEqual(scan(db, "quiz", "shift", sample(now, 41)), report)
            with self.assertRaises(ValueError):
                scan(db, "quiz", "shift", sample(now))
            self.assertEqual(len(reports(db)), 5)
            self.assertEqual(db.execute("SELECT DISTINCT batch FROM trusted").fetchall(), [("2",)])
            scan(db, "other", "shift", sample(now, 41), now)
            scan(db, "quiz", "fixed", sample(now), now)
            self.assertEqual(db.execute("SELECT count(*) FROM trusted WHERE batch='fixed' AND NOT expired").fetchone()[0], 20)
            self.assertEqual(db.execute("SELECT count(*) FROM trusted WHERE feed='other'").fetchone()[0], 20)
