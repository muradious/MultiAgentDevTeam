"""Held-out harness: applies db/schema.sql to a fresh DB, imports the generated app, gives a test client."""
import importlib.util
import os
import sqlite3
import sys

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    app_dir = os.environ["APP_DIR"]
    db = tmp_path / "test.db"
    con = sqlite3.connect(db)
    con.executescript(open(os.path.join(app_dir, "db/schema.sql")).read())
    con.commit()
    con.close()
    monkeypatch.setenv("DB_PATH", str(db))
    monkeypatch.chdir(app_dir)
    sys.path.insert(0, app_dir)
    try:
        spec = importlib.util.spec_from_file_location("app_under_test", os.path.join(app_dir, "app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(app_dir)
    return mod.app.test_client()
