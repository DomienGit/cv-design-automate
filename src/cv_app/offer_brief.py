"""Najważniejsze informacje o ofercie jako zwykły tekst do skopiowania z panelu.

Tekst jest dla zewnętrznego narzędzia do CV: dane z maila i strony oferty (tytuł,
firma, miejsce, tryb, wynagrodzenie, technologie, wymagania, obowiązki), a gdy oferta
jest niepełna, także oczyszczona treść jej strony (``Offer.description``).
"""

from __future__ import annotations

from cv_app.models import Offer
from cv_app.work_mode import WORK_MODE_LABELS, WorkMode, sort_modes


def _bullets(items: list[str]) -> list[str]:
    return [f"- {item}" for item in items]


def offer_brief(offer: Offer) -> str:
    head = [f"Stanowisko: {offer.title}"]
    if offer.company:
        head.append(f"Firma: {offer.company}")
    if offer.locations:
        head.append(f"Lokalizacja: {', '.join(offer.locations)}")
    modes = [WORK_MODE_LABELS[WorkMode(m)] for m in sort_modes(offer.work_modes)]
    if modes:
        head.append(f"Tryb pracy: {', '.join(modes)}")
    if offer.salary:
        head.append(f"Wynagrodzenie: {offer.salary}")
    if offer.language:
        head.append(f"Język oferty: {offer.language.upper()}")
    if offer.url:
        head.append(f"Link: {offer.url}")

    parts = ["\n".join(head)]
    if offer.technologies:
        parts.append(f"Technologie: {', '.join(offer.technologies)}")
    if offer.requirements:
        parts.append("\n".join(["Wymagania:", *_bullets(offer.requirements)]))
    if offer.responsibilities:
        parts.append("\n".join(["Obowiązki:", *_bullets(offer.responsibilities)]))
    if offer.description:
        parts.append("Treść ze strony oferty:\n" + offer.description.strip())
    return "\n\n".join(parts) + "\n"
