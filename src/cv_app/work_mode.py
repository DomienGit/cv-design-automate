"""Tryb pracy oferty: stacjonarny, hybrydowy, zdalny (oferta może mieć kilka).

Zapisujemy kody ``office`` / ``hybrid`` / ``remote`` (``Offer.work_modes``), a w panelu
pokazujemy polskie nazwy. „Office”, „praca stacjonarna”, „on-site” to ``office``.

Gdzie portale podają tryb na stronie oferty (sprawdzone na zapisanych stronach):

- Pracuj.pl: ``"workModes":[{"code":"full-office" | "hybrid" | "home-office" ...}]``
  w danych strony i ``<li data-test="sections-benefit-work-modes-<kod>">``.
- JustJoin.it: ``"workplaceType":{"label":"office","value":"office"}`` w danych strony
  (zapis jako obiekt ma tylko oglądana oferta; podobne oferty mają sam tekst).
- No Fluff Jobs: ``location`` oferty w ``<script id="serverApp-state">``: ``remote``
  to liczba dni zdalnych w tygodniu (5 = w pełni zdalna), ``remoteFlexible`` i
  ``hybridDesc`` oznaczają hybrydę; na stronie „Hybrydowo” / „100% współpraca zdalna”.
- theprotocol.it: ``data-test="content-workModes"`` („stacjonarna”, „hybrydowa”,
  „zdalna”, po angielsku „hybrid” itd.).
- Ogólnie: JSON-LD ``jobLocationType: TELECOMMUTE`` oznacza pracę zdalną.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from enum import StrEnum

from bs4 import BeautifulSoup


class WorkMode(StrEnum):
    OFFICE = "office"
    HYBRID = "hybrid"
    REMOTE = "remote"

    @property
    def label(self) -> str:
        return WORK_MODE_LABELS[self]


WORK_MODE_LABELS: dict[WorkMode, str] = {
    WorkMode.OFFICE: "stacjonarny",
    WorkMode.HYBRID: "hybrydowy",
    WorkMode.REMOTE: "zdalny",
}

_ORDER = list(WorkMode)

# Kolejność ma znaczenie: „home office” to praca zdalna, nie biuro.
_PATTERNS: list[tuple[WorkMode, re.Pattern[str]]] = [
    (
        WorkMode.REMOTE,
        re.compile(
            r"home[\s-]?office|zdaln\w*|\bremote\w*|telecommute|"
            r"praca\s+z\s+domu|work\s+from\s+home|\bwfh\b",
            re.I,
        ),
    ),
    (WorkMode.HYBRID, re.compile(r"hybryd\w*|hybrid\w*", re.I)),
    (
        WorkMode.OFFICE,
        re.compile(
            r"full[\s-]?office|stacjonarn\w*|\boffice\b|on[\s-]?site|onsite|w\s+biurze|"
            r"\bbiurow\w*|in[\s-]office",
            re.I,
        ),
    ),
]


def sort_modes(modes: Iterable[str | WorkMode]) -> list[str]:
    """Bez powtórzeń, w stałej kolejności: stacjonarny, hybrydowy, zdalny."""
    found = {WorkMode(m) for m in modes if m in WorkMode._value2member_map_}
    return [m.value for m in _ORDER if m in found]


def modes_from_text(*texts: str | None) -> list[str]:
    """Tryby rozpoznane w tekście, np. „praca stacjonarna, praca hybrydowa”."""
    found: set[WorkMode] = set()
    for text in texts:
        if not text:
            continue
        rest = text
        for mode, pattern in _PATTERNS:
            if pattern.search(rest):
                found.add(mode)
                rest = pattern.sub(" ", rest)  # „home office” nie liczy się jako biuro
    return sort_modes(found)


def work_mode_labels(modes: Iterable[str]) -> list[str]:
    return [WorkMode(m).label for m in sort_modes(modes)]


# --- odczyt ze strony oferty -------------------------------------------------------------

_PRACUJ_JSON = re.compile(r'"workModes"\s*:\s*\[(.*?)\]', re.S)
_PRACUJ_CODE = re.compile(r'"code"\s*:\s*"([\w-]+)"')
_PRACUJ_CODES = {
    "full-office": WorkMode.OFFICE,
    "hybrid": WorkMode.HYBRID,
    "home-office": WorkMode.REMOTE,
}
# Dane strony JustJoin.it są w skrypcie Next.js jako tekst z ucieczką cudzysłowów.
_JUSTJOIN_OBJECT = re.compile(
    r'\\?"workplaceType\\?"\s*:\s*\{\\?"label\\?"\s*:\s*\\?"(\w+)\\?"\s*,'
    r'\s*\\?"value\\?"\s*:\s*\\?"(\w+)\\?"\s*\}'
)


def _pracuj(soup: BeautifulSoup, html: str) -> list[str]:
    modes: list[str] = []
    for node in soup.select('[data-test^="sections-benefit-work-modes"]'):
        code = str(node.get("data-test", "")).removeprefix("sections-benefit-work-modes-")
        if code in _PRACUJ_CODES:
            modes.append(_PRACUJ_CODES[code])
        else:  # np. kilka trybów w jednym punkcie: odczyt z tekstu
            modes.extend(modes_from_text(node.get_text(" ", strip=True)))
    if not modes:
        match = _PRACUJ_JSON.search(html)
        if match:
            codes = _PRACUJ_CODE.findall(match.group(1))
            modes = [_PRACUJ_CODES[c] for c in codes if c in _PRACUJ_CODES]
    return sort_modes(modes)


def _theprotocol(soup: BeautifulSoup) -> list[str]:
    nodes = soup.select('[data-test="content-workModes"]')
    return modes_from_text(*(n.get_text(" ", strip=True) for n in nodes))


def _justjoin(html: str) -> list[str]:
    match = _JUSTJOIN_OBJECT.search(html)
    return modes_from_text(match.group(2)) if match else []


def _nofluff(soup: BeautifulSoup) -> list[str]:
    script = soup.find("script", id="serverApp-state")
    if script is not None and script.string:
        try:
            state = json.loads(script.string)
        except json.JSONDecodeError:
            state = {}
        posting = next(
            (v for k, v in state.items() if k.startswith("/posting/") and isinstance(v, dict)),
            None,
        )
        location = posting.get("location") if posting else None
        if isinstance(location, dict) and "remote" in location:
            days = location.get("remote") or 0
            if isinstance(days, int) and days >= 5:
                return [WorkMode.REMOTE.value]
            if days or location.get("remoteFlexible") or location.get("hybridDesc"):
                return [WorkMode.HYBRID.value]
            return [WorkMode.OFFICE.value]
    nodes = soup.select('[data-cy="location_remote"], [data-cy="location_pin"]')
    return modes_from_text(*(n.get_text(" ", strip=True) for n in nodes))


def _json_ld(ld: dict) -> list[str]:
    value = ld.get("jobLocationType")
    values = value if isinstance(value, list) else [value]
    if any(isinstance(v, str) and v.upper() == "TELECOMMUTE" for v in values):
        return [WorkMode.REMOTE.value]
    return []


def extract_work_modes(soup: BeautifulSoup, html: str, ld: dict | None = None) -> list[str]:
    """Tryb pracy ze strony oferty dowolnego z obsługiwanych portali (może być pusty)."""
    for reader in (
        lambda: _pracuj(soup, html),
        lambda: _theprotocol(soup),
        lambda: _justjoin(html),
        lambda: _nofluff(soup),
        lambda: _json_ld(ld or {}),
    ):
        modes = reader()
        if modes:
            return modes
    return []
