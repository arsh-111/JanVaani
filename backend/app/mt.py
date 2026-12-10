"""Local translation between English, Marathi and Hindi: IndicTrans2 (AI4Bharat, MIT licence) on CTranslate2.

No text ever leaves the server: there is no translation API here. Two distilled int8 checkpoints are used, kept under
/data/models (not shipped in the image: a few hundred MB, and the download needs a Hugging Face account that accepted
the model's terms):
    en-indic  English -> Marathi / Hindi        (MT_MODEL_DIR,       default /data/models/indictrans2-en-indic)
    indic-en  Marathi / Hindi -> English        (MT_INDIC_EN_DIR,    default /data/models/indictrans2-indic-en)
Marathi <-> Hindi goes through English. Only one model is in memory at a time (1 GB RAM target).

    HF_TOKEN=hf_xxx python -m app.mt setup all      # or: setup en-indic | setup indic-en
    python -m app.mt "Name of the person" mr        # try it: text, target [, source (default en)]

Without a model the matching directions return None: forms keep their printed wording until the translation memory
or a supervisor fills it in (pdfform/localize.py). Machine wording is a draft the supervisor reviews before publishing.
"""
from __future__ import annotations

import logging
import os
import sys
import tarfile
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger("JanVaani.mt")
TAGS = {"mr": "mar_Deva", "hi": "hin_Deva", "en": "eng_Latn"}
_BPCC = "https://huggingface.co/datasets/ai4bharat/BPCC/resolve/main/additional"
# direction -> (folder env, default folder, folder used before /data/models, archive env, distilled checkpoint archive)
MODELS = {
    "en-indic": ("MT_MODEL_DIR", "/data/models/indictrans2-en-indic", "/data/mt/indictrans2-en-indic",
                 "MT_ARCHIVE_URL", f"{_BPCC}/en-indic-dist.tar.gz"),
    "indic-en": ("MT_INDIC_EN_DIR", "/data/models/indictrans2-indic-en", "/data/mt/indictrans2-indic-en",
                 "MT_INDIC_EN_ARCHIVE_URL", f"{_BPCC}/indic-en-dist.tar.gz"),
}


def model_dir(direction: str = "en-indic") -> Path:
    env, default, legacy, _, _ = MODELS[direction]
    if os.environ.get(env):
        return Path(os.environ[env])
    return Path(legacy) if not Path(default).exists() and Path(legacy).exists() else Path(default)


def _find(root: Path) -> tuple[Path, Path, Path] | None:
    """(CTranslate2 model folder, source SentencePiece model, target SentencePiece model) anywhere under root;
    an int8 port is preferred (smallest, fastest on CPU)."""
    if not root.exists():
        return None
    models = sorted((p.parent for p in root.rglob("model.bin")), key=lambda p: ("int8" not in p.name.lower(), str(p)))
    src = next(iter(sorted(root.rglob("model.SRC"))), None)
    tgt = next(iter(sorted(root.rglob("model.TGT"))), None)
    return (models[0], src, tgt) if models and src and tgt else None


@lru_cache(maxsize=1)  # one model in RAM at a time: loading the other direction drops this one
def _load(direction: str) -> Any:
    found = _find(model_dir(direction))
    if not found:
        return None
    try:
        import ctranslate2
        import sentencepiece as spm
    except ImportError:  # pragma: no cover - the packages are in requirements.txt
        log.warning("ctranslate2 / sentencepiece not installed: local translation off")
        return None
    path, src, tgt = found
    threads = int(os.environ.get("MT_THREADS", "2"))
    translator = ctranslate2.Translator(str(path), device="cpu", compute_type="int8", inter_threads=1, intra_threads=threads)
    return translator, spm.SentencePieceProcessor(model_file=str(src)), spm.SentencePieceProcessor(model_file=str(tgt))


def available(direction: str | None = None) -> bool:
    """Is the model for `direction` (or, with None, any model) installed and loadable?"""
    found = [d for d in ([direction] if direction else MODELS) if _find(model_dir(d))]
    if not found:
        return False
    try:
        return _load(found[0]) is not None
    except Exception as e:  # noqa: BLE001  a broken model folder must not break uploads
        log.warning("local translation model could not be loaded: %s", type(e).__name__)
        return False


def _run(direction: str, texts: list[str], src: str, tgt: str, beam_size: int) -> list[str | None]:
    loaded = _load(direction) if texts and _find(model_dir(direction)) else None
    if loaded is None:
        return [None] * len(texts)
    translator, sp_src, sp_tgt = loaded
    batch = [[TAGS[src], TAGS[tgt], *sp_src.encode(" ".join(t.split()), out_type=str)] for t in texts]
    results = translator.translate_batch(batch, beam_size=beam_size, max_decoding_length=256,
                                         max_batch_size=int(os.environ.get("MT_BATCH", "16")))
    return [(sp_tgt.decode_pieces(r.hypotheses[0]).strip() or None) if r.hypotheses else None for r in results]


def translate(texts: list[str], src: str, tgt: str, beam_size: int = 4) -> list[str | None]:
    """Translate texts src -> tgt (en | mr | hi). None for a text that could not be translated (model missing)."""
    if src not in TAGS or tgt not in TAGS or src == tgt:
        return [None] * len(texts)
    if src == "en":
        return _run("en-indic", texts, src, tgt, beam_size)
    if tgt == "en":
        return _run("indic-en", texts, src, tgt, beam_size)
    pivot = translate(texts, src, "en", beam_size)  # Marathi <-> Hindi through English
    ok = [p for p in pivot if p]
    out = iter(translate(ok, "en", tgt, beam_size))
    return [next(out) if p else None for p in pivot]


# ------------------------------------------------------------------ one-time install
def setup(direction: str = "en-indic", token: str | None = None) -> Path:
    """Download AI4Bharat's distilled checkpoint for `direction` once and keep only what translation needs (the
    CTranslate2 model and the two SentencePiece models). Needs a Hugging Face token whose account accepted the
    IndicTrans2 terms; nothing is sent anywhere afterwards."""
    import httpx

    token = token or os.environ.get("HF_TOKEN")
    if not token:
        raise SystemExit("Set HF_TOKEN (a Hugging Face token whose account accepted the IndicTrans2 / BPCC terms).")
    dest = model_dir(direction)
    url = os.environ.get(MODELS[direction][3]) or MODELS[direction][4]
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "download.tar.gz"
    with httpx.stream("GET", url, headers={"Authorization": f"Bearer {token}"}, follow_redirects=True,
                      timeout=httpx.Timeout(60, read=600)) as r:
        if r.status_code in (401, 403):
            raise SystemExit("Hugging Face refused the download: accept the terms of ai4bharat/BPCC and "
                             "the IndicTrans2 distilled models with this account, then retry.")
        r.raise_for_status()
        with archive.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
    keep = 0
    with tarfile.open(archive) as tar:
        for m in tar.getmembers():
            name = m.name.lower()
            wanted = name.endswith(("model.src", "model.tgt")) or ("ct2" in name and "int8" in name)
            if m.isfile() and wanted and ".." not in Path(m.name).parts and not Path(m.name).is_absolute():
                tar.extract(m, dest, filter="data")
                keep += 1
    archive.unlink(missing_ok=True)
    _load.cache_clear()
    if not _find(dest):
        raise SystemExit(f"Downloaded, but no CTranslate2 model + SentencePiece models were found in {dest}.")
    log.info("local translation model installed in %s (%d files)", dest, keep)
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1:2] == ["setup"]:
        which = sys.argv[2] if len(sys.argv) > 2 else "en-indic"
        for d in (MODELS if which == "all" else [which]):
            print(setup(d))
    elif len(sys.argv) >= 3:
        src = sys.argv[3] if len(sys.argv) > 3 else "en"
        print(translate([sys.argv[1]], src, sys.argv[2])[0] or "(model not installed)")
    else:
        print(__doc__)
