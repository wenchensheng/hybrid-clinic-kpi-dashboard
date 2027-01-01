"""Smoke tests: data quality guarantees, every KPI query runs, and dashboard JSON is consistent."""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from build_db import DB, load_queries

RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
CLEAN_CSV = PROCESSED / "appointments_clean.csv"
DASHBOARD_JSON = ROOT / "docs" / "data" / "dashboard.json"
RAW_TABLES = ("clinics.csv", "providers.csv", "patients.csv", "provider_sessions.csv")


def _db_has_appointments() -> bool:
    if not DB.exists():
        return False
    try:
        con = sqlite3.connect(DB)
        try:
            n = con.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return False
    return n > 0


def ensure_pipeline_outputs() -> None:
    """Build git-ignored pipeline outputs so `pytest` works on a fresh clone.

    `data/raw/` and `data/processed/` are regenerated and not committed, so the
    smoke tests cannot assume `python run_all.py` has already been run. When the
    clean CSV, SQLite DB, or raw dimension tables are missing, generate the
    seeded synthetic extract, clean it, and load SQLite. The CMS download and
    notebook execution are skipped: tests do not use them, and the tidy CMS
    subset plus dashboard JSON are already committed.
    """
    raw_ready = all((RAW / name).exists() for name in RAW_TABLES)
    clean_ready = CLEAN_CSV.exists()
    db_ready = _db_has_appointments()
    dashboard_ready = DASHBOARD_JSON.exists()
    if raw_ready and clean_ready and db_ready and dashboard_ready:
        return

    import build_db
    import clean
    import generate_synthetic

    if not raw_ready:
        generate_synthetic.main()
    if not clean_ready or not raw_ready:
        clean.run()
    if not db_ready or not clean_ready or not raw_ready:
        build_db.build()
    if not dashboard_ready:
        import export_dashboard

        export_dashboard.main()


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_pipeline_outputs()
        cls.con = sqlite3.connect(DB)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_clean_data_has_no_defects(self):
        a = pd.read_csv(CLEAN_CSV)
        self.assertFalse(a.appt_id.duplicated().any())
        self.assertFalse(a[["patient_id", "modality_scheduled", "status"]].isna().any().any())
        self.assertTrue(a.lead_days.between(0, 180).all())
        self.assertTrue(set(a.status) <= {"completed", "no_show", "cancelled"})

    def test_every_kpi_query_runs_and_returns_rows(self):
        for name, sql in load_queries().items():
            with self.subTest(query=name):
                self.assertGreater(len(pd.read_sql_query(sql, self.con)), 0)

    def test_dashboard_totals_match_database(self):
        d = json.loads(DASHBOARD_JSON.read_text())
        n_db = self.con.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
        self.assertEqual(sum(d["cube"]["scheduled"]), n_db)
        self.assertEqual(len(d["findings"]["headlines"]), 5)


if __name__ == "__main__":
    unittest.main()
