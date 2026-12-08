"""Local English -> Marathi / Hindi translation: IndicTrans2 (AI4Bharat, MIT licence) on CTranslate2, on this server.

No text ever leaves the server: there is no translation API here. The model is not shipped inside the image (a few
hundred MB, and its download needs a Hugging Face account that accepted the model's terms). Install it once:

    HF_TOKEN=hf_xxx python -m app.mt setup         # -> MT_MODEL_DIR (default /data/mt/indictrans2-en-indic)
    python -m app.mt "Name of the person" mr       # try it

Without the model `available()` is False: forms keep their English wording until the translation memory or a
supervisor fills it in (pdfform/localize.py). Machine wording is a draft the supervisor reviews before publishing.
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
TAGS = {"mr": "mar_Deva", "hi": "hin_Deva"}
SOURCE_TAG = "eng_Latn"
# The distilled en->Indic checkpoint (fairseq + CTranslate2 ports) published by AI4Bharat with IndicTrans2.
ARCHIVE_URL = os.environ.get("MT_ARCHIVE_URL",
                             "https://huggingface.co/datasets/ai4bharat/BPCC/resolve/main/additional/en-indic-dist.tar.gz")


def model_dir() -> Path:
    return Path(os.environ.get("MT_MODEL_DIR") or "/data/mt/indictrans2-en-indic")


def _find(root: Path) -> tuple[Path, Path, Path] | None:
    """(CTranslate2 model folder, source SentencePiece model, target SentencePiece model) anywhere under root;
    an int8 port is preferred (smallest, fastest on CPU)."""
    if not root.exists():
        return None
    models = sorted((p.parent for p in root.rglob("model.bin")), key=lambda p: ("int8" not in p.name.lower(), str(p)))
    src = next(iter(sorted(root.rglob("model.SRC"))), None)
    tgt = next(iter(sorted(root.rglob("model.TGT"))), None)
    return (models[0], src, tgt) if models and src and tgt else None


@lru_cache(maxsize=1)
def _load() -> Any:
    found = _find(model_dir())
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
    translator = ctranslate2.Translator(str(path), device="cpu", inter_threads=1, intra_threads=threads)
    return translator, spm.SentencePieceProcessor(model_file=str(src)), spm.SentencePieceProcessor(model_file=str(tgt))


def available() -> bool:
    try:
        return _load() is not None
    except Exception as e:  # noqa: BLE001  a broken model folder must not break uploads
        log.warning("local translation model could not be loaded: %s", type(e).__name__)
        return False


def translate(texts: list[str], lang: str, beam_size: int = 4) -> list[str | None]:
    """Translate English texts into `lang` (mr | hi). None for every text when the model is not installed."""
    loaded = _load() if lang in TAGS else None
    if loaded is None or not texts:
        return [None] * len(texts)
    translator, sp_src, sp_tgt = loaded
    batch = [[SOURCE_TAG, TAGS[lang], *sp_src.encode(" ".join(t.split()), out_type=str)] for t in texts]
    results = translator.translate_batch(batch, beam_size=beam_size, max_decoding_length=256,
                                         max_batch_size=int(os.environ.get("MT_BATCH", "16")))
    out: list[str | None] = []
    for r in results:
        text = sp_tgt.decode_pieces(r.hypotheses[0]).strip() if r.hypotheses else ""
        out.append(text or None)
    return out


# ------------------------------------------------------------------ one-time install
def setup(token: str | None = None) -> Path:
    """Download AI4Bharat's distilled en->Indic checkpoint once and keep only what translation needs (the
    CTranslate2 model and the two SentencePiece models). Needs a Hugging Face token whose account accepted the
    IndicTrans2 terms; nothing is sent anywhere afterwards."""
    import httpx

    token = token or os.environ.get("HF_TOKEN")
    if not token:
        raise SystemExit("Set HF_TOKEN (a Hugging Face token whose account accepted the IndicTrans2 / BPCC terms).")
    dest = model_dir()
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "download.tar.gz"
    with httpx.stream("GET", ARCHIVE_URL, headers={"Authorization": f"Bearer {token}"}, follow_redirects=True,
                      timeout=httpx.Timeout(60, read=600)) as r:
        if r.status_code in (401, 403):
            raise SystemExit("Hugging Face refused the download: accept the terms of ai4bharat/BPCC and "
                             "ai4bharat/indictrans2-en-indic-dist-200M with this account, then retry.")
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
        print(setup())
    elif len(sys.argv) >= 3:
        print(translate([sys.argv[1]], sys.argv[2])[0] if available() else "(model not installed)")
    else:
        print(__doc__)
