"""Pre-generated question audio: fixed questionnaire sentences are synthesised once and reused; anything else is
live and never stored; login is required; a cache problem falls back to live TTS."""
import pytest

from app import providers, ttscache
from app.forms import load_form, phrase, reload_form

from .test_integration import client, login  # noqa: F401  (fixture re-use)


class FakeTTS:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.fail = False

    async def synthesize(self, text, lang):
        if self.fail:
            raise RuntimeError("sarvam down")
        self.calls.append((text, lang))
        return b"RIFF" + text.encode()[:20]


@pytest.fixture()
def tts(monkeypatch, tmp_path):
    fake = FakeTTS()
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    monkeypatch.delenv("TTS_CACHE_ENABLED", raising=False)
    for lang in ("MR", "HI", "EN"):
        monkeypatch.delenv(f"SARVAM_TTS_SPEAKER_{lang}", raising=False)
    monkeypatch.setattr(providers, "tts_status", lambda: {"active": "sarvam", "warning": None})
    monkeypatch.setattr(providers, "make_tts", lambda: fake)
    ttscache._allowed_texts.cache_clear()
    return fake


def _q(fid="age", lang="mr"):
    return load_form()["by_id"][fid]["prompts"][lang]


def _get(client, token, text, lang="mr", **headers):  # noqa: F811
    return client.get("/api/tts", params={"text": text, "lang": lang},
                      headers={"Authorization": f"Bearer {token}", **headers} if token else headers)


def test_first_call_synthesises_and_stores_second_is_a_hit(client, tts):  # noqa: F811
    token = login(client)
    r1 = _get(client, token, _q())
    assert r1.status_code == 200 and r1.headers["x-tts-cache"] == "miss" and len(tts.calls) == 1
    r2 = _get(client, token, _q())
    assert r2.headers["x-tts-cache"] == "hit" and r2.content == r1.content and len(tts.calls) == 1
    assert r2.headers["cache-control"] == "private, no-cache" and r2.headers["etag"].strip('"') == \
        ttscache.cache_key(_q(), "mr")
    assert list(ttscache.cache_dir().glob("*/*.wav"))  # stored on disk
    # the browser revalidates by hash: no body, no Sarvam call
    r3 = _get(client, token, _q(), **{"If-None-Match": r2.headers["etag"]})
    assert r3.status_code == 304 and len(tts.calls) == 1


def test_spoken_lead_ins_and_fixed_reasks_are_cached(client, tts):  # noqa: F811
    token = login(client)
    for text in (f"{phrase('hi', 'lead_first')} {_q(lang='hi')}", phrase("hi", "reask_missing", question=_q(lang="hi")),
                 phrase("hi", "manual_entry"), "सुनाई नहीं दिया, कृपया फिर से बताइए।"):
        assert _get(client, token, text, "hi").headers["x-tts-cache"] == "miss"
        assert _get(client, token, text, "hi").headers["x-tts-cache"] == "hit"


def test_other_text_language_or_voice_is_a_miss(client, tts, monkeypatch):  # noqa: F811
    token = login(client)
    _get(client, token, _q())
    assert _get(client, token, _q("name")).headers["x-tts-cache"] == "miss"  # another question
    assert _get(client, token, _q(lang="en"), "en").headers["x-tts-cache"] == "miss"  # another language
    monkeypatch.setenv("SARVAM_TTS_SPEAKER_MR", "ritu")  # another voice: never the old audio
    assert _get(client, token, _q()).headers["x-tts-cache"] == "miss"
    assert len(tts.calls) == 4


def test_dynamic_text_is_never_cached_or_shared(client, tts):  # noqa: F811
    token = login(client)
    dynamic = [
        "सुनीता पाटील, तुमचे वय किती पूर्ण वर्षे आहे?",  # a name
        phrase("mr", "reask_out_of_range", detail="वय 230", question=_q()),  # a re-ask with the heard value
        phrase("mr", "clarify_ambiguous", options="52 / 25"),
    ]
    for text in dynamic:
        for _ in range(2):
            r = _get(client, token, text)
            assert r.headers["x-tts-cache"] == "live" and r.headers["cache-control"] == "no-store"
            assert "etag" not in r.headers
    assert len(tts.calls) == 6 and not list(ttscache.cache_dir().glob("*/*.wav"))


def test_cache_failure_falls_back_to_live_tts(client, tts, monkeypatch):  # noqa: F811
    token = login(client)

    class Broken:
        def get(self, key):
            raise OSError("disk gone")

        def put(self, key, data):
            raise OSError("disk gone")

    monkeypatch.setattr(ttscache, "store", lambda: Broken())
    r = _get(client, token, _q())
    assert r.status_code == 200 and r.content.startswith(b"RIFF") and len(tts.calls) == 1


def test_switch_off_means_live_tts_as_before(client, tts, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TTS_CACHE_ENABLED", "false")
    token = login(client)
    for _ in range(2):
        assert _get(client, token, _q()).headers["x-tts-cache"] == "live"
    assert len(tts.calls) == 2


def test_login_required(client, tts):  # noqa: F811
    assert _get(client, None, _q()).status_code == 401
    assert not tts.calls


def test_new_questionnaire_rebuilds_the_allowlist(tts):
    assert _q() in ttscache.allowed_texts("mr")
    reload_form()  # what a supervisor's PDF upload calls
    assert ttscache._allowed_texts.cache_info().currsize == 0
