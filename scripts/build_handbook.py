"""Extract the agricultural reference PDFs into page records for the handbook search tool.

    python scripts/build_handbook.py

Reads data/knowledge/raw/*.pdf (listed in SOURCES with their titles and URLs)
and writes data/knowledge/handbook_pages.jsonl: one JSON object per page with
source id, title, page number and text. Pages without text are skipped.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "knowledge" / "raw"
OUT = ROOT / "data" / "knowledge" / "handbook_pages.jsonl"

SOURCES = {
    "tagem_sebze_zararlilari": {
        "title": "Sebze Zararlıları Zirai Mücadele Teknik Talimatları (TAGEM, Bitki Sağlığı Araştırmaları Daire Başkanlığı)",
        "url": "https://www.tarimorman.gov.tr/TAGEM/Belgeler/yayin/Sebze%20Zararl%C4%B1lar%C4%B1%20Zirai%20M%C3%BCcadele%20Teknik%20Talimatlar%C4%B1.pdf",
    },
    "hatay_domates_biber": {
        "title": "Domates ve Biber Hastalık ve Zararlıları: Doğa Dostu Önlemler ve Mücadele Yöntemleri (İklim Dostu Çiftlikler, Hatay)",
        "url": "https://iklimdostuciftlikler.bugday.org/kaynaklar/hatay/Hatay%20-%20Domates-Biber.pdf",
    },
}


def main() -> None:
    count = 0
    with OUT.open("w", encoding="utf-8") as out:
        for source, meta in SOURCES.items():
            path = RAW / f"{source}.pdf"
            if not path.exists():
                print(f"missing {path} (download it from {meta['url']})", file=sys.stderr)
                continue
            doc = pdfium.PdfDocument(str(path))
            for i in range(len(doc)):
                text = " ".join(doc[i].get_textpage().get_text_range().split())
                if len(text) < 80:
                    continue
                out.write(json.dumps({"source": source, "title": meta["title"], "url": meta["url"],
                                      "page": i + 1, "text": text}, ensure_ascii=False) + "\n")
                count += 1
    print(f"wrote {count} pages to {OUT}")


if __name__ == "__main__":
    main()
