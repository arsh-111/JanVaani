"""Accuracy and speed check for free-text answer extraction (rules + AI clean-up).

    docker compose exec backend python -m app.aibench          # transcripts from the database + built-in cases
    docker compose exec backend python -m app.aibench --all    # also send clean answers to the AI (comparison)
    (calls are 2 s apart to stay inside Groq's free-plan token limit; --fast sends them back to back)

Prints, per answer: what was heard, the rule result, whether the AI was needed, the AI result (verified against the
transcript) and the AI time. Needs LLM_PROVIDER=groq and GROQ_API_KEY; without them only the rules are shown.
Runs locally; nothing is stored.
"""
from __future__ import annotations

import asyncio
import statistics
import sys
import time

from . import extraction as ex
from .db import Transcript, get_db, init_db
from .forms import load_form
from .providers import llm_status, make_llm
from .providers.base import LLMProvider

BUILT_IN = [
    ("name", "my name is abhi"), ("name", "Mazha poorn naav Harshal Shivaji Shirke."),
    ("name", "माझं पूर्ण नाव Harshal आहे, Harshal Shivaji Shirke."), ("name", "Achha karke diya hai waise usne."),
    ("name", "Okay, toh listen par thoda kaam karna padega."), ("name", "माय नेम इज अभी"),
    ("name", "Achha ji listen, my name is Kavita Pawar okay"), ("mpw_anm_name", "माहीत नाही."),
    ("address", "I live in Shivapur near the temple"), ("address", "Okay so we live in house 12, near the Maruti temple, Shivapur."),
    ("village", "my village is Shivapur"), ("phc", "we go to the Palus PHC"), ("address", "माझा पत्ता घर क्रमांक १२, शिवापूर"),
    ("name", "हां जी, मेरा नाम सुनीता पाटील है, सुनीता"), ("village", "आम्ही शिवापूरला राहतो"),
]


def _from_db(limit: int = 80) -> list[tuple[str, str]]:
    text_fields = [f["id"] for f in load_form()["fields"] if f["type"] == "text"]
    with get_db() as db:
        rows = db.query(Transcript.field_id, Transcript.text).filter(Transcript.field_id.in_(text_fields)) \
            .order_by(Transcript.id.desc()).limit(500).all()
    seen, out = set(), []
    for fid, text in rows:
        if (fid, text) not in seen and text and len(text) < 200:
            seen.add((fid, text))
            out.append((fid, text))
    return out[:limit]


async def main(send_all: bool, pace: float = 2.0) -> None:
    init_db()
    llm = make_llm()
    has_ai = type(llm).extract_span is not LLMProvider.extract_span
    status = llm_status()
    print(f"AI: {status['active']} {status.get('model', '')}" + (f"  ({status['warning']})" if status.get("warning") else ""))
    form = load_form()["by_id"]
    cases = [c for c in BUILT_IN if c[0] in form] + [c for c in _from_db() if c not in BUILT_IN]
    times: list[float] = []
    fails = 0
    print(f"{'field':12} {'heard':48} {'rules':30} {'AI?':4} {'AI result':30} ms")
    for fid, heard in cases:
        r = ex.extract(fid, heard)
        rule = "don't know" if r.status == "skipped" else (r.value if r.status == "ok" else f"({r.status})")
        need = ex.needs_ai(fid, r)
        ai_out, ms = "", ""
        if has_ai and (need or (send_all and r.status == "ok")):
            if times and pace:
                await asyncio.sleep(pace)  # real interviews are spread out; the free plan allows 8,000 tokens a minute
            t0 = time.perf_counter()
            res = await llm.extract_span(form[fid], heard, "mr")
            took = (time.perf_counter() - t0) * 1000
            times.append(took)
            ms = f"{took:.0f}"
            if res is None:
                ai_out, fails = "(failed)", fails + 1
            elif res["status"] == "answer":
                span = ex.verify_span(res["value"], heard)
                ai_out = ex.tidy(fid, span) if span else f"REFUSED: {res['value']}"
            else:
                ai_out = res["status"]
        print(f"{fid:12} {heard[:48]:48} {str(rule)[:30]:30} {'yes' if need else '-':4} {ai_out[:30]:30} {ms}")
    n_need = sum(1 for fid, h in cases if ex.needs_ai(fid, ex.extract(fid, h)))
    print(f"\n{len(cases)} answers; {n_need} needed the AI ({n_need * 100 // max(len(cases), 1)}%).")
    if times:
        p90 = sorted(times)[max(0, int(len(times) * 0.9) - 1)]
        print(f"AI calls: {len(times)}, failed: {fails}, median {statistics.median(times):.0f} ms, p90 {p90:.0f} ms, "
              f"max {max(times):.0f} ms (the interview never waits for these).")


if __name__ == "__main__":
    asyncio.run(main("--all" in sys.argv, 0.0 if "--fast" in sys.argv else 2.0))
