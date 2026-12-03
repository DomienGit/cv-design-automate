#!/usr/bin/env python3
"""Sortuje CV (PDF) z folderu skryptu do podfolderów według treści.

Podfoldery: devops, adminit, backend, helpdesk, ai.

Jak działa:
- tekst z PDF wyciąga `pdftotext` (poppler, szybki, w C); gdy go brak, próbuje `pypdf`,
- pliki są przetwarzane równolegle (wątki),
- każda kategoria ma listę słów kluczowych z wagami; tytuł CV (pierwsze linie)
  liczy się dużo mocniej niż reszta, bo CV mają wspólny stack (Linux, Docker, Python),
- CV trafia do kategorii z najwyższym wynikiem; gdy wynik jest zerowy albo remis,
  plik zostaje na miejscu i jest wypisany w raporcie.

Użycie:
    python3 sortuj_cv.py            # przenosi pliki
    python3 sortuj_cv.py --dry-run  # tylko pokazuje, co by zrobił
    python3 sortuj_cv.py -v         # dodatkowo wyniki punktowe każdej kategorii
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Ile pierwszych niepustych linii traktujemy jako „nagłówek” (imię + tytuł CV).
HEADER_LINES = 6
HEADER_WEIGHT = 10

# Słowa kluczowe: wzorzec regex (na tekście bez polskich znaków, małymi literami) -> waga.
KEYWORDS: dict[str, dict[str, int]] = {
    "devops": {
        r"\bdevops\b": 5,
        r"\bsre\b|site reliability": 4,
        r"\bci/?cd\b": 2,
        r"\bkubernetes\b|\bk8s\b": 2,
        r"\bterraform\b": 2,
        r"\bansible\b": 2,
        r"\bhelm\b": 2,
        r"github actions|gitlab ci|jenkins": 2,
        r"\bprometheus\b|\bgrafana\b": 1,
        r"infrastructure as code|\biac\b": 2,
        r"\bcloud engineer\b|\bplatform engineer\b": 4,
        r"\baws\b": 1,
        r"\bdocker\b": 1,
    },
    "adminit": {
        r"administrator": 5,
        r"\badmin\b": 3,
        r"sysadmin|system administrator|systems? engineer": 5,
        r"administracj\w*": 3,
        r"\blinux\b": 1,
        r"\bwindows server\b": 3,
        r"active directory|\bgpo\b": 3,
        r"\bsystemd\b|\bssh\b": 1,
        r"\bvps\b|serwer\w*|\bserver\w*": 1,
        r"\bsieci?\b|\bnetwork\w*|\blan\b|\bvlan\b": 1,
        r"\bvmware\b|proxmox|hyper-?v": 2,
        r"kopi\w* zapasow\w*|\bbackup\w*": 1,
        r"\bnginx\b|\bcaddy\b": 1,
    },
    "backend": {
        r"backend|back-end": 5,
        r"developer|programist\w*|deweloper\w*": 4,
        r"software engineer": 4,
        r"\bpython\b": 1,
        r"\bfastapi\b|\bdjango\b|\bflask\b": 3,
        r"\brest\b|\bapi\b": 1,
        r"\bsql\w*\b|postgres\w*|mysql|sqlite": 1,
        r"\borm\b|sqlalchemy|sqlmodel": 2,
        r"\bpytest\b|testy jednostkowe|unit test\w*": 2,
        r"\bcelery\b|\bredis\b": 1,
    },
    "helpdesk": {
        r"help ?desk": 6,
        r"service ?desk": 6,
        r"wsparci\w* (techniczn|uzytkownik)\w*|it support|technical support": 5,
        r"\bsupport\b": 2,
        r"pierwsz\w* lini\w*|1st line|first line|\bl1\b|\bl2\b": 3,
        r"zgloszen\w*|ticket\w*": 2,
        r"\bitil\b": 2,
        r"stanowisk\w* pracy|workstation": 2,
        r"office ?365|microsoft 365|\bm365\b": 2,
        r"drukark\w*|printer\w*|peryferyj\w*": 2,
        r"\be12\b": 1,
    },
    "ai": {
        r"\bai\b|sztuczn\w* inteligencj\w*|artificial intelligence": 3,
        r"machine learning|uczeni\w* maszynow\w*|\bml\b": 4,
        r"\bllm\w*\b|large language model": 4,
        r"\bmlops\b": 4,
        r"\brag\b|embedding\w*|wektorow\w*|vector": 2,
        r"prompt\w*": 2,
        r"openai|anthropic|claude|langchain|hugging ?face": 2,
        r"pytorch|tensorflow|scikit|sklearn|pandas|numpy": 2,
        r"data scien\w*|analiz\w* danych": 3,
    },
}

COMPILED = {
    cat: [(re.compile(p), w) for p, w in pats.items()] for cat, pats in KEYWORDS.items()
}


def normalize(text: str) -> str:
    """Małe litery, bez polskich znaków (ł -> l itd.)."""
    text = text.lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def extract_text(pdf: Path) -> str:
    if shutil.which("pdftotext"):
        res = subprocess.run(
            ["pdftotext", "-layout", "-q", str(pdf), "-"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
        if res.returncode == 0:
            return res.stdout
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError(
            "brak pdftotext i pypdf (zainstaluj: sudo apt install poppler-utils)"
        ) from None
    return "\n".join(page.extract_text() or "" for page in PdfReader(pdf).pages)


def score(text: str) -> dict[str, int]:
    lines = [ln for ln in normalize(text).splitlines() if ln.strip()]
    header = "\n".join(lines[:HEADER_LINES])
    body = "\n".join(lines[HEADER_LINES:])
    scores = {}
    for cat, pats in COMPILED.items():
        total = 0
        for rx, w in pats:
            total += HEADER_WEIGHT * w * len(rx.findall(header))
            # w treści liczymy maks. 3 wystąpienia, żeby jedno słowo nie zdominowało wyniku
            total += w * min(len(rx.findall(body)), 3)
        scores[cat] = total
    return scores


def classify(pdf: Path) -> tuple[Path, str | None, dict[str, int], str | None]:
    try:
        scores = score(extract_text(pdf))
    except Exception as exc:  # noqa: BLE001 - raportujemy i idziemy dalej
        return pdf, None, {}, str(exc)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    if best_score == 0:
        return pdf, None, scores, "brak słów kluczowych (skan bez tekstu?)"
    if ranked[1][1] == best_score:
        return pdf, None, scores, f"remis: {best} / {ranked[1][0]}"
    return pdf, best, scores, None


def unique_target(target: Path) -> Path:
    """Nie nadpisuje istniejącego pliku: dopisuje (1), (2)…"""
    if not target.exists():
        return target
    n = 1
    while True:
        cand = target.with_name(f"{target.stem} ({n}){target.suffix}")
        if not cand.exists():
            return cand
        n += 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="nic nie przenosi")
    ap.add_argument("-v", "--verbose", action="store_true", help="pokaż wyniki punktowe")
    args = ap.parse_args()

    base = Path(__file__).resolve().parent
    pdfs = sorted(p for p in base.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    if not pdfs:
        print(f"Brak plików PDF w {base}")
        return 0

    for cat in KEYWORDS:
        (base / cat).mkdir(exist_ok=True)

    with ThreadPoolExecutor() as pool:
        results = list(pool.map(classify, pdfs))

    moved, skipped = 0, 0
    for pdf, cat, scores, problem in results:
        details = "  " + ", ".join(f"{c}={s}" for c, s in scores.items()) if args.verbose else ""
        if cat is None:
            skipped += 1
            print(f"[pominięto] {pdf.name}: {problem}{details}")
            continue
        target = unique_target(base / cat / pdf.name)
        if not args.dry_run:
            shutil.move(pdf, target)
        moved += 1
        print(f"{pdf.name} -> {cat}/{target.name}{details}")

    verb = "Do przeniesienia" if args.dry_run else "Przeniesiono"
    print(f"\n{verb}: {moved}, pominięto: {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
