"""Listen mode: the 'awaiting' event carries per-section answered/total counts for the grouped question list."""
from app.forms import load_form

from .test_integration import client, login, read_until  # noqa: F401  (fixture re-use)


def test_awaiting_has_section_counts_in_form_order(client):  # noqa: F811
    token = login(client)
    rid = client.post("/api/sessions", json={"lang": "mr"}, headers={"Authorization": f"Bearer {token}"}).json()["record_id"]
    seen: list[dict] = []
    with client.websocket_connect(f"/ws/session/{rid}?token={token}&lang=mr&conv=auto&mode=manual") as ws:
        aw = read_until(ws, {"awaiting"}, seen)
        prog = next(e for e in seen if e["type"] == "progress")
    secs = aw["sections"]
    form_order = [s["id"] for s in load_form()["sections"]]
    assert [s["id"] for s in secs] == [x for x in form_order if x in {s["id"] for s in secs}]
    assert sum(s["total"] for s in secs) == prog["total"] and sum(s["answered"] for s in secs) == prog["answered"]
    general = next(s for s in secs if s["id"] == "general")
    assert general["answered"] == general["total"]  # prefilled from the ASHA's profile
    assert {r["section"] for r in aw["remaining"]} <= {s["id"] for s in secs}
