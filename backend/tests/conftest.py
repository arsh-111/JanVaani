import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AI_MODE", "mock")
os.environ["PYTHONUTF8"] = "1"
os.environ.setdefault("PBKDF2_ITERATIONS", "1000")  # fast tests; production uses 600k
os.environ["EMAIL_PROVIDER"] = "mock"  # tests never send real email (the mock keeps messages in accounts.OUTBOX)
# Never pick up an official PDF uploaded on this machine: tests run against the bundled (generated) form.
os.environ["FORM_STORE"] = str(Path(__file__).resolve().parent / ".form_store_unused")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from app import config, db as dbmod

    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setattr(config.settings, "database_url", url)
    dbmod.init_db(url)
    return dbmod


def full_female_answers(**over):
    from app.forms import fields

    ans = {"asha_name": "Sunita Demo", "village": "Shivapur", "mpw_anm_name": "Rekha Demo", "sub_centre": "Shivapur SC",
           "phc": "Wadgaon PHC", "date": "2026-11-27", "name": "Test Person", "age": 52, "sex": "F",
           "health_insurance_scheme": "Y", "telephone": "9876543210", "address": "House 12, Shivapur",
           "a2_tobacco": "never", "a3_alcohol": "N", "a4_waist": 78, "a5_activity": "ge150",
           "a6_family_history": "N", "c_cooking_fuel": ["lpg"], "c_occupational": ["none"]}
    for f in fields():
        if f["section"] in ("B1", "B2"):
            ans[f["id"]] = "N"
    ans.update(over)
    return ans


@pytest.fixture(autouse=True)
def _form_library_isolated():
    """Every test starts on the built-in form: no default left over from another test's app start-up."""
    from app.forms import reload_form, set_default_dir

    set_default_dir(None)
    reload_form()
    yield
    set_default_dir(None)
    reload_form()


def login(client, user="supervisor", pw="super123") -> dict:
    return {"Authorization": "Bearer " + client.post("/api/auth/login", json={"username": user, "password": pw}).json()["token"]}
