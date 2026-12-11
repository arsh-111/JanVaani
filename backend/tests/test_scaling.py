"""Single-server scaling: interview writes run off the event loop in order, edits made during a live interview are
never undone by it, and the record lists are paged queries on stored summaries."""
import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from app import summary
from app.db import Record, get_db
from app.repository import OrderedWriter

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def _hdr(t):
    return {"Authorization": f"Bearer {t}"}


def test_ordered_writer_runs_in_order_off_the_event_loop():
    seen: list[tuple[int, int]] = []

    def work(i: int) -> int:
        time.sleep(0.02 if i == 0 else 0)  # the first call is the slowest: order must still hold
        seen.append((i, threading.get_ident()))
        return i * 10

    async def main() -> tuple[list[int], int, float]:
        w = OrderedWriter()
        loop_thread = threading.get_ident()
        t0 = time.perf_counter()
        futs = [w.submit(work, i) for i in range(5)]
        submitted = time.perf_counter() - t0  # submitting never waits for the work
        await w.flush()
        return [f.result() for f in futs], loop_thread, submitted

    results, loop_thread, submitted = asyncio.run(main())
    assert results == [0, 10, 20, 30, 40]
    assert [i for i, _ in seen] == [0, 1, 2, 3, 4]
    assert all(t != loop_thread for _, t in seen)
    assert submitted < 0.02


def test_ordered_writer_keeps_going_after_a_failed_write():
    def boom() -> None:
        raise RuntimeError("disk full")

    async def main() -> int:
        w = OrderedWriter()
        w.submit(boom)
        ok = w.submit(lambda: 7)
        await w.flush()
        return ok.result()

    assert asyncio.run(main()) == 7


def test_an_edit_during_a_live_interview_is_not_undone_by_it(client):  # noqa: F811
    asha = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(asha)).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={asha}&lang=mr&conv=auto&mode=auto") as ws:
        read_until(ws, {"question"}, seen)
        ws.send_text(json.dumps({"type": "utterance", "text": "माझं नाव सुनीता पाटील आहे"}))
        read_until(ws, {"answer_extracted"}, seen)
        r = client.patch(f"/api/records/{rid}", headers=_hdr(asha), json={"answers": {"age": 52}})
        assert r.status_code == 200 and r.json()["answers"]["age"] == 52
        ws.send_text(json.dumps({"type": "skip", "field_id": "sex"}))  # the session saves again after the edit
        ws.send_text(json.dumps({"type": "ping"}))
        read_until(ws, {"pong"}, seen)
    answers = client.get(f"/api/records/{rid}", headers=_hdr(asha)).json()["answers"]
    assert answers["age"] == 52 and answers.get("name")


def _start(client, token):  # noqa: F811
    return client.post("/api/sessions", json={"lang": "mr"}, headers=_hdr(token)).json()["record_id"]


def test_record_lists_are_paged_newest_first_without_gaps_or_repeats(client):  # noqa: F811
    asha = login(client)
    made = [_start(client, asha) for _ in range(7)]
    sup = login(client, "supervisor", "super123")
    got: list[str] = []
    stamps: list[str] = []
    url, q = "/api/records", {"view": "all", "limit": 3}
    page = client.get(url, params=q, headers=_hdr(sup)).json()
    while page:
        assert len(page) <= 3
        got += [r["id"] for r in page]
        stamps += [r["created_at"] for r in page]
        last = page[-1]
        page = client.get(url, params={**q, "before": last["created_at"], "before_id": last["id"]}, headers=_hdr(sup)).json()
    assert sorted(got) == sorted(made) and len(got) == len(set(got))
    assert stamps == sorted(stamps, reverse=True)  # newest first
    assert client.get("/api/records?limit=501", headers=_hdr(sup)).status_code == 422


def test_counts_match_the_lists_and_follow_the_stored_summary(client):  # noqa: F811
    asha = login(client)
    rid = _start(client, asha)
    sup = login(client, "supervisor", "super123")
    counts = client.get("/api/records/counts", headers=_hdr(sup)).json()
    for view in ("review", "all", "drafts"):
        assert counts[view] == len(client.get(f"/api/records?view={view}", headers=_hdr(sup)).json())
    with get_db() as db:
        rec = db.get(Record, rid)
        assert rec.to_review is not None  # computed when the record was created
        assert rec.summary_name is None
    client.patch(f"/api/records/{rid}", headers=_hdr(asha), json={"answers": {"name": "Kavita Pawar", "age": 52}})
    row = next(r for r in client.get("/api/records?view=all", headers=_hdr(sup)).json() if r["id"] == rid)
    assert row["name"] == "Kavita Pawar"


def test_abandoned_drafts_have_their_own_view(client):  # noqa: F811
    asha = login(client)
    rid = _start(client, asha)
    sup = login(client, "supervisor", "super123")
    with get_db() as db:  # started two days ago and never finished
        db.get(Record, rid).updated_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    ids = lambda v: {r["id"] for r in client.get(f"/api/records?view={v}", headers=_hdr(sup)).json()}  # noqa: E731
    assert rid in ids("drafts") and rid not in ids("all") and rid not in ids("review")
    assert client.get("/api/records/counts", headers=_hdr(sup)).json()["drafts"] >= 1


def test_older_records_get_their_summary_at_start_up(client):  # noqa: F811
    asha = login(client)
    rid = _start(client, asha)
    client.patch(f"/api/records/{rid}", headers=_hdr(asha), json={"answers": {"name": "Kavita Pawar"}})
    with get_db() as db:  # as written before the summary columns existed
        db.execute(update(Record).where(Record.id == rid).values(to_review=None, summary_name=None))
        db.commit()
    with get_db() as db:
        assert summary.backfill(db) >= 1
    with get_db() as db:
        rec = db.get(Record, rid)
        assert rec.to_review is not None and rec.summary_name == "Kavita Pawar"
