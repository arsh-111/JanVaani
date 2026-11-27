"""Command line for the official-form pipeline.

  python -m app.pdfform ingest [form.pdf]      read the PDF -> forms/active/{form,layout,report}.json + template.pdf
                                              (default: the bundled official CBAC PDF)
  python -m app.pdfform sample out.pdf         fill the official PDF with a synthetic sample record
  python -m app.pdfform grid out.pdf           coordinate grid on the form pages (calibration aid)
  python -m app.pdfform overlay out.pdf        every detected answer place drawn and labelled on the form
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "ingest"
    if cmd == "ingest":
        from ..forms import BUNDLED_DIR
        from .store import bundled_pdf, ingest

        src = Path(argv[1]) if len(argv) > 1 else bundled_pdf()
        report = ingest(src.read_bytes(), src.name, target=BUNDLED_DIR)
        print(json.dumps(report["summary"], ensure_ascii=False, indent=1))
        for w in report["warnings"]:
            print("warning:", w)
        return 0
    out = Path(argv[1]) if len(argv) > 1 else Path(f"{cmd}.pdf")
    if cmd == "sample":
        from .fill import render_record, sample_answers

        out.write_bytes(render_record(sample_answers(), {"record_id": "SAMPLE", "confirmed_by": "(sample data)"}))
    elif cmd in ("grid", "overlay"):
        from . import debug

        out.write_bytes(debug.grid() if cmd == "grid" else debug.overlay())
    else:
        print(__doc__)
        return 2
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
