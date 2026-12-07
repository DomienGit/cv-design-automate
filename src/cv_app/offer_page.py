"""Strona oferty: pobranie (wolno, z cache), ekstrakcja treści, uzupełnienie oferty.

Kolejność:

1. HTML z cache (``<data_dir>/cache/offers/<source>/<numer>.html``), jeśli jest
   świeży (``CV_APP_OFFER_CACHE_DAYS``); inaczej pobranie z sieci, najwyżej jedna
   strona co ``CV_APP_OFFER_FETCH_DELAY`` sekund (domyślnie 2).
2. Ekstrakcja deterministyczna: dane JSON-LD ``JobPosting``, sekcje ``data-test``
   Pracuj.pl i nagłówki typu „Nasze wymagania” / „Your responsibilities” (także
   nagłówki No Fluff Jobs, JustJoin.it i theprotocol.it, np. „Wymagania obowiązkowe”).
   Gdy brakuje wymagań albo obowiązków, odczyt tekstowy (``_sections_from_text``):
   nagłówki pisane zwykłym akapitem („Kogo szukamy?”, „Do Twoich zadań należy:”)
   rozpoznawane po słowach kluczowych, punkty z wielu list, linii „- ” / „·” albo akapitów.
3. Gdy z HTML nie da się wyciągnąć wymagań ani obowiązków, ekstrakcja przez AI
   (:func:`cv_app.claude_client.run_claude`) z oczyszczonego tekstu strony.
4. Gdy nic się nie uda, oferta zostaje z danymi z maila i flagą ``incomplete``.
   Jeśli strona się pobrała, a wymagań i obowiązków brak, do ``Offer.description``
   trafia oczyszczona treść strony (:func:`page_digest`, bez AI), żeby w panelu dało
   się skopiować najważniejsze informacje do zewnętrznego narzędzia.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from bs4 import BeautifulSoup, Tag
from pydantic import BaseModel, Field
from sqlmodel import Session

from cv_app.claude_client import ClaudeError, run_claude
from cv_app.config import Settings
from cv_app.models import Offer
from cv_app.work_mode import WorkMode, extract_work_modes, sort_modes

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)
MAX_TEXT_FOR_AI = 15_000  # znaków tekstu strony w prompcie ekstrakcji
MAX_ITEMS = 25
MAX_DIGEST_CHARS = 6_000  # znaków treści strony zapisywanej przy niepełnej ofercie


class FetchError(Exception):
    """Strony oferty nie udało się pobrać."""


class OfferDetails(BaseModel):
    """Treść oferty ze strony (niezależna od portalu)."""

    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    language: Literal["pl", "en"] | None = None
    locations: list[str] = Field(default_factory=list, max_length=10)
    requirements: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    responsibilities: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    technologies: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    work_modes: list[WorkMode] = Field(default_factory=list, max_length=3)

    @property
    def has_content(self) -> bool:
        return bool(self.requirements or self.responsibilities)


# --- pobieranie: tempo i cache ---------------------------------------------------------


@dataclass
class RateLimiter:
    """Najwyżej jedno wywołanie co ``delay`` sekund."""

    delay: float
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            remaining = self.delay - (self.clock() - self._last)
            if remaining > 0:
                self.sleep(remaining)
        self._last = self.clock()


class PageCache:
    def __init__(self, settings: Settings) -> None:
        self.root = settings.data_dir / "cache" / "offers"
        self.max_age = timedelta(days=settings.offer_cache_days)

    def path(self, source: str, external_id: str) -> Path:
        safe = re.sub(r"[^\w.-]", "_", external_id)
        return self.root / re.sub(r"[^\w-]", "_", source) / f"{safe}.html"

    def get(self, source: str, external_id: str) -> str | None:
        path = self.path(source, external_id)
        if not path.is_file():
            return None
        age = datetime.now(UTC) - datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if age > self.max_age:
            return None
        return path.read_text(encoding="utf-8")

    def put(self, source: str, external_id: str, html: str) -> None:
        path = self.path(source, external_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")


Fetcher = Callable[[str, Settings], str]


def _looks_blocked(status: int, html: str) -> bool:
    return status in (403, 429, 503) or "cf-challenge" in html or "Just a moment..." in html


def call_with_deadline(fn: Callable[[], str], seconds: float, what: str) -> str:
    """Wywołuje ``fn`` w osobnym wątku i przerywa czekanie po ``seconds``.

    Limity httpx i Playwrighta dotyczą pojedynczych operacji, więc strona, która
    wysyła dane bardzo powoli albo zawiesza przeglądarkę, mogłaby blokować całe
    pobieranie ofert. Wątek, który nie skończył w czasie, zostaje porzucony (daemon).
    """
    import threading

    box: dict[str, object] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # przekazujemy dalej w wątku głównym
            box["error"] = exc

    thread = threading.Thread(target=run, name="offer-fetch", daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise FetchError(f"{what}: brak odpowiedzi w {seconds:.0f} s, pomijam.")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["value"]  # type: ignore[return-value]


def http_fetch(url: str, settings: Settings) -> str:
    """Pobiera stronę zwykłym zapytaniem HTTP; przy blokadzie próbuje przeglądarką."""
    import httpx

    try:
        response = httpx.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "pl,en;q=0.8"},
            timeout=settings.offer_fetch_timeout,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        raise FetchError(f"Nie udało się pobrać {url}: {exc}") from exc
    if _looks_blocked(response.status_code, response.text):
        return browser_fetch(url, settings)
    if response.status_code >= 400:
        raise FetchError(f"Strona oferty zwróciła kod {response.status_code}: {url}")
    return response.text


def browser_fetch(url: str, settings: Settings) -> str:
    """Pobiera stronę przez Chromium (Playwright), gdy portal blokuje zwykłe zapytania."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    from cv_app.render import chromium_launch_args

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**chromium_launch_args(settings))
            try:
                page = browser.new_page(user_agent=USER_AGENT, locale="pl-PL")
                response = page.goto(
                    url, wait_until="domcontentloaded", timeout=settings.offer_fetch_timeout * 1000
                )
                if response is not None and response.status >= 400:
                    raise FetchError(f"Strona oferty zwróciła kod {response.status}: {url}")
                return page.content()
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise FetchError(f"Przeglądarka nie pobrała {url}: {exc}") from exc


# --- ekstrakcja z HTML -----------------------------------------------------------------

_SECTION_HEADINGS: dict[str, tuple[str, ...]] = {
    "responsibilities": (
        "zakres obowiązków",
        "twój zakres obowiązków",
        "obowiązki",
        "czym będziesz się zajmować",
        "your responsibilities",
        "responsibilities",
        "what you will do",
        "what you'll do",
        "your tasks",
        "tasks",
        "twoje zadania",
        "zadania",
    ),
    "requirements": (
        "nasze wymagania",
        "wymagania",
        "czego oczekujemy",
        "our requirements",
        "requirements",
        "what we expect",
        "qualifications",
        "wymagania obowiązkowe",  # No Fluff Jobs
        "obowiązkowe",
        "must have",
        "must-have",
        "obligatory",
        "requirements: must have",
        "oczekiwania",
        "our expectations",
    ),
    "technologies": (
        "technologie",
        "technologie, których używamy",
        "technologies we use",
        "technologies",
        "tech stack",
        "stack technologiczny",
    ),
}

_OPTIONAL_MARKERS = ("optional", "nice", "mile widziane")


def _text(node: Tag) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in items:
        item = item.strip(" •·-–;")
        key = item.lower()
        if item and key not in seen and len(item) <= 400:
            seen.add(key)
            out.append(item)
    return out[:MAX_ITEMS]


def _list_items(node: Tag) -> list[str]:
    items = [_text(li) for li in node.find_all("li")]
    return [i for i in items if i]


def _from_json_ld(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else data.get("@graph", [data])
        for item in candidates:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def _html_list(value: object) -> list[str]:
    """Pole JSON-LD (tekst albo HTML z listą) → lista punktów."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if not isinstance(value, str) or not value.strip():
        return []
    fragment = BeautifulSoup(value, "html.parser")
    items = _list_items(fragment)
    if items:
        return items
    return [p.strip() for p in re.split(r"\n+|•", fragment.get_text("\n")) if p.strip()]


def _sections_by_data_test(soup: BeautifulSoup) -> dict[str, list[str]]:
    """Pracuj.pl: ``data-test="section-requirements"`` itd."""
    found: dict[str, list[str]] = {}
    for key in ("responsibilities", "requirements", "technologies"):
        for node in soup.select(f'[data-test*="section-{key}"]'):
            items: list[str] = []
            for li in node.find_all("li"):
                text = _text(li)
                parent_test = " ".join(
                    str(p.get("data-test", "")) for p in li.parents if isinstance(p, Tag)
                ).lower()
                if text and any(m in parent_test for m in _OPTIONAL_MARKERS):
                    text += " (mile widziane)"
                if text:
                    items.append(text)
            if not items and key == "technologies":
                items = [_text(n) for n in node.select('[data-test*="item-technologies"]')]
            if items:
                found.setdefault(key, []).extend(items)
    return found


def _sections_by_heading(soup: BeautifulSoup) -> dict[str, list[str]]:
    """Ogólny portal: lista punktów pod nagłówkiem „Wymagania”, „Responsibilities”..."""
    found: dict[str, list[str]] = {}
    for heading in soup.find_all(["h1", "h2", "h3", "h4", "strong", "b"]):
        label = _text(heading).lower().rstrip(":")
        key = next(
            (k for k, names in _SECTION_HEADINGS.items() if label in names),
            None,
        )
        if key is None or key in found:
            continue
        lst = heading.find_next(["ul", "ol"])
        if lst is not None:
            items = _list_items(lst)
            if items:
                found[key] = items
    return found


_PL_WORDS = re.compile(
    r"\b(i|oraz|w|z|na|do|się|jest|dla|wymagania|obowiązków|doświadczenie|znajomość)\b"
)
_EN_WORDS = re.compile(r"\b(and|the|with|for|of|to|is|you|we|experience|knowledge|skills)\b")


def detect_language(text: str) -> Literal["pl", "en"]:
    low = text.lower()
    pl = len(_PL_WORDS.findall(low)) + 3 * len(re.findall(r"[ąćęłńóśźż]", low)) // 10
    en = len(_EN_WORDS.findall(low))
    return "en" if en > pl * 1.5 else "pl"


def visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    lines = [" ".join(line.split()) for line in soup.get_text("\n").splitlines()]
    return "\n".join(line for line in lines if line)


_DIGEST_DROP_TAGS = (
    "script", "style", "noscript", "svg", "header", "footer", "nav", "aside",
    "form", "button", "iframe", "template", "select", "input",
)  # fmt: skip
_DIGEST_NOISE_ATTR = re.compile(r"cookie|consent|gdpr|newsletter|breadcrumb", re.I)
_BLOCK_TAGS = ("p", "div", "section", "article", "td", "dd", "dt")
# Pojedyncze linie interfejsu portali, które nic nie mówią o ofercie.
_DIGEST_NOISE_LINES = {
    "aplikuj", "aplikuj teraz", "zapisz", "zapisz ofertę", "udostępnij", "pokaż więcej",
    "zobacz więcej", "rozwiń", "zwiń", "apply", "apply now", "save", "share",
    "show more", "see more", "more", "więcej",
}  # fmt: skip


def _digest_root(html: str, *, prefer_ld: bool = True) -> Tag | BeautifulSoup:
    """Fragment strony z treścią oferty: opis z JSON-LD albo ``<main>`` / ``<article>``."""
    soup = BeautifulSoup(html, "html.parser")
    ld = _from_json_ld(soup) if prefer_ld else {}
    description = ld.get("description") if ld else None
    if isinstance(description, str) and len(description) >= 200:
        return BeautifulSoup(description, "html.parser")
    for tag in soup(list(_DIGEST_DROP_TAGS)):
        tag.decompose()
    noisy = [
        tag
        for tag in soup.find_all(True)
        if _DIGEST_NOISE_ATTR.search(
            " ".join([str(tag.get("id") or ""), *(tag.get("class") or [])])
        )
    ]
    for tag in noisy:
        if not getattr(tag, "decomposed", False):
            tag.decompose()
    return soup.find("main") or soup.find("article") or soup.body or soup


def _digest_lines(root: Tag | BeautifulSoup) -> list[str]:
    """Treść fragmentu jako linie: „## ” nagłówki, „- ” punkty, akapity osobno."""
    for br in root.find_all("br"):
        br.replace_with("\n")
    # Od najgłębszych: punkt listy i nagłówek to jedna linia, nawet z pogrubieniami.
    for li in reversed(root.find_all("li")):
        text = _text(li)
        li.clear()
        li.append(f"\n- {text}\n" if text else "")
    for h in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        text = _text(h)
        h.clear()
        h.append(f"\n\n## {text}\n" if text else "")
    for tag in reversed(root.find_all(list(_BLOCK_TAGS))):
        if tag.find(["li", "h1", "h2", "h3", "h4", "h5", "h6", *_BLOCK_TAGS]):
            continue  # blok z innymi blokami w środku: zostaje podzielony na linie
        text = "\n".join(" ".join(part.split()) for part in tag.get_text("").split("\n"))
        tag.clear()
        tag.append(f"\n{text}\n" if text else "")

    lines: list[str] = []
    for raw in root.get_text("").splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if line.lower().strip(" :»") in _DIGEST_NOISE_LINES or line in ("-", "##"):
            continue
        if line.startswith("## ") and lines and lines[-1]:
            lines.append("")
        if lines and line == lines[-1]:
            continue
        lines.append(line)

    return lines


def page_digest(html: str, max_chars: int = MAX_DIGEST_CHARS) -> str:
    """Najważniejsza treść strony oferty jako czytelny tekst (bez AI).

    Nagłówki dostają „## ”, punkty list „- ”, akapity są w osobnych liniach. Pomija
    skrypty, menu, stopkę, banery cookies i przyciski. Tekst jest przycinany do
    ``max_chars`` na granicy linii.
    """
    lines = _digest_lines(_digest_root(html))
    out: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > max_chars:
            out.append("[…]")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out).strip()


# --- sekcje z tekstu (nagłówki pisane akapitem) ----------------------------------------
#
# Wiele ofert (zwłaszcza JustJoin.it) ma nagłówki sekcji jako zwykły akapit, np.
# „Kogo szukamy?”, „Do Twoich zadań będzie należało:”, „Realizację projektu ułatwi Ci”,
# a punkty jako osobne listy, akapity albo linie z „- ”. Dlatego drugi, tekstowy
# odczyt: treść w liniach (jak w :func:`page_digest`) i nagłówki po słowach kluczowych.

_HEADING_STOP = (
    "oferujemy", "we offer", "benefit", "expect from us", "co zyskasz", "co zyskujesz",
    "zapewniamy", "mamy dla ciebie", "pracodawca oferuje", "what's in it for you",
    "perks", "dlaczego", "why ", "why?", "o nas", "about us", "kim jesteśmy",
    "o firmie", "about the company", "o kliencie", "rekrutac", "recruitment",
    "lokalizacja", "location", "miejsce pracy", "wynagrodzenie", "salary",
    "model współpracy", "jak pracujemy", "zadbamy", "terms", "work setup", "hiring",
    "proces rekrut", "etapy", "next steps", "languages", "języki", "similar offers",
)  # fmt: skip
_HEADING_NICE = (
    "mile widziane", "nice to have", "nice-to-have", "nice to haves", "an advantage",
    "atutem", "dodatkowym atutem", "plusem", "is a plus", "be a plus", "bonus",
)  # fmt: skip
_HEADING_TECH = (
    "technologie", "technologies", "tech stack", "stack technolog", "our stack",
    "required skills", "wymagane umiejętności",  # JustJoin.it: „Python Junior” itd.
)  # fmt: skip
_SKILL_LEVEL = re.compile(
    r"\s+(junior|regular|mid|advanced|senior|master|expert|nice to have)$", re.I
)
# Słowa, które wystarczą nawet bez „:” / „?” na końcu linii.
_HEADING_REQ_STRONG = (
    "wymaga", "wymagan", "obowiązkowe", "oczekuj", "kogo szukamy", "potrzebne", "potrzebujesz",
    "ułatwi ci", "twój profil", "profil kandydata", "o tobie", "jeśli posiadasz",
    "requir", "qualification", "must have", "must-have", "your profile", "who you are",
    "about you", "looking for", "look for", "expertise", "sets you apart", "successful",
    "have a match", "ideal candidate", "you bring", "what we expect", "dla nas ważne",
)  # fmt: skip
_BULLET = re.compile(r"^[-·•●▪◦*–—]\s+")
_HEADING_RESP = (
    "obowiązki", "obowiązków", "obowiązkami", "zadania", "zadań", "czym będziesz",
    "co będziesz", "będziesz odpowiedzialn",
    "odpowiedzialna za", "odpowiedzialny za", "zakres", "twoja rola", "na czym polega",
    "responsibilit", "what you will do", "what you'll do", "what you will be doing",
    "your role", "your tasks", "tasks", "day to day", "day-to-day", "you will", "your job",
    "scope", "achieve", "make an impact", "your mission", "role will focus", "wkład",
)  # fmt: skip
# Słabsze: tylko w linii zakończonej „:” / „?” albo w nagłówku HTML.
_HEADING_REQ_WEAK = (
    "umiejętnoś", "kwalifikac", "jeśli", "jeżeli", "skills", "experience", "you have",
    "you should", "you need", "personality", "kompetencje",
)  # fmt: skip
_MAX_HEADING_LEN = 90
_MAX_TITLE_WORDS = 3  # krótki tytuł bez słów kluczowych („Automation”) = podgrupa sekcji


def _classify_heading(line: str) -> tuple[str | None, bool]:
    """Linia → (sekcja albo „other”, czy to pewny nagłówek); (None, False) = treść."""
    is_html_heading = line.startswith("## ")
    label = line[3:] if is_html_heading else line
    label = re.sub(r"^[^\w(]+|[^\w)?:]+$", "", label).strip()
    low = label.lower()
    if not low or len(low) > _MAX_HEADING_LEN or line.startswith("- "):
        return None, False
    punctuated = low.endswith((":", "?"))
    marked = is_html_heading or punctuated
    if low.endswith(".") and not is_html_heading:
        return None, False

    def has(words: tuple[str, ...]) -> bool:
        return any(re.search(r"(?<!\w)" + re.escape(w), low) for w in words)

    if has(_HEADING_STOP):
        return ("other", True) if marked or len(low) <= 40 else (None, False)
    if has(_HEADING_NICE):
        return "nice", True
    if has(_HEADING_TECH) and (marked or low in _HEADING_TECH):
        return "technologies", True
    if has(_HEADING_REQ_STRONG):
        return "requirements", True
    if has(_HEADING_RESP):
        return "responsibilities", True
    if marked and has(_HEADING_REQ_WEAK):
        return "requirements", False
    if marked:
        return "other", False
    if len(low) <= 50 and label[:1].isupper() and len(low.split()) > _MAX_TITLE_WORDS:
        return "title", False  # nieznany tytuł sekcji, np. „Tak o Ciebie zadbamy”
    return None, False


def _sections_from_lines(lines: list[str]) -> dict[str, list[str]]:
    """Sekcje z linii tekstu: punkty („- ”) pod nagłówkiem, a gdy ich nie ma, akapity."""
    found: dict[str, list[str]] = {}
    key: str | None = None
    bullets: list[str] = []
    paragraphs: list[str] = []

    def close() -> None:
        if key in (None, "other"):
            return
        items = bullets or [p for p in paragraphs if len(p) <= 400][:10]
        if key == "nice":
            found.setdefault("requirements", []).extend(f"{i} (mile widziane)" for i in items)
        elif key == "technologies":
            # Z akapitów tylko wyliczenia („Python, Docker”), nie pojedyncze dopiski.
            for item in bullets or [p for p in paragraphs if "," in p]:
                found.setdefault(key, []).extend(
                    _SKILL_LEVEL.sub("", t.strip())
                    for t in re.split(r",|;|\s\|\s", item)
                    if t.strip()
                )
        else:
            found.setdefault(key, []).extend(items)

    for line in lines:
        if not line:
            continue
        line = _BULLET.sub("- ", line)  # „· punkt”, „• punkt” z akapitów = punkty listy
        kind, sure = _classify_heading(line)
        if kind == "title":
            # Nieznany tytuł zamyka sekcję, w której są już punkty; inaczej to zwykła linia.
            if key in (None, "other") or not bullets:
                paragraphs.append(line)
                continue
            kind = "other"
        if kind is not None:
            # Dopisek w środku sekcji („W zależności od doświadczenia:”) nie zamyka jej,
            # dopóki nie ma w niej żadnych punktów.
            if not sure and key not in (None, "other") and not bullets and not paragraphs:
                continue
            close()
            key, bullets, paragraphs = kind, [], []
            continue
        if line.startswith("- "):
            bullets.append(line[2:].strip())
        elif not line.startswith("## "):
            paragraphs.append(line)
    close()
    return found


def _sections_from_text(html: str, ld: dict) -> dict[str, list[str]]:
    """Sekcje z opisu JSON-LD, a gdy tam nic nie ma, z treści strony."""
    found: dict[str, list[str]] = {}
    roots = []
    description = ld.get("description") if ld else None
    if isinstance(description, str) and description.strip():
        roots.append(lambda: BeautifulSoup(description, "html.parser"))
    roots.append(lambda: _digest_root(html, prefer_ld=False))
    for make_root in roots:
        for key, items in _sections_from_lines(_digest_lines(make_root())).items():
            found.setdefault(key, items)
        if found.get("requirements") or found.get("responsibilities"):
            break
    return found


def extract_from_html(html: str) -> OfferDetails:
    """Ekstrakcja bez AI. Zwraca to, co udało się znaleźć (może być puste)."""
    soup = BeautifulSoup(html, "html.parser")
    ld = _from_json_ld(soup)

    sections = _sections_by_heading(soup)
    sections.update(_sections_by_data_test(soup))
    if ld and isinstance(ld.get("description"), str):
        # JustJoin.it i inne: cała treść w JSON-LD ``description`` (HTML z nagłówkami).
        for key, items in _sections_by_heading(
            BeautifulSoup(ld["description"], "html.parser")
        ).items():
            sections.setdefault(key, items)
    if ld:
        for key, value in (
            ("responsibilities", _html_list(ld.get("responsibilities"))),
            (
                "requirements",
                _html_list(ld.get("qualifications"))
                or _html_list(ld.get("experienceRequirements")),
            ),
            ("technologies", _html_list(ld.get("skills"))),
        ):
            if value:
                sections.setdefault(key, value)
    if not (sections.get("requirements") and sections.get("responsibilities")):
        # Nagłówki jako zwykłe akapity („Kogo szukamy?”), punkty bez wspólnej listy.
        for key, items in _sections_from_text(html, ld).items():
            if not sections.get(key):
                sections[key] = items

    title_node = soup.select_one('[data-test="text-positionName"]') or soup.find("h1")
    company_node = soup.select_one('[data-test="text-employerName"]')
    org = ld.get("hiringOrganization") if isinstance(ld.get("hiringOrganization"), dict) else {}
    company = _text(company_node) if company_node else org.get("name")
    if company:
        company = re.sub(r"\s*O firmie\s*$", "", company).strip() or None

    locations: list[str] = []
    for place in ld.get("jobLocation", []) if isinstance(ld.get("jobLocation"), list) else []:
        city = (
            (place.get("address") or {}).get("addressLocality") if isinstance(place, dict) else None
        )
        if city:
            locations.append(city)

    body = (
        " ".join(sections.get("requirements", []) + sections.get("responsibilities", []))
        or visible_text(html)[:3000]
    )
    return OfferDetails(
        title=(_text(title_node) if title_node else ld.get("title")) or None,
        company=company,
        language=detect_language(body),
        locations=_dedupe(locations),
        requirements=_dedupe(sections.get("requirements", [])),
        responsibilities=_dedupe(sections.get("responsibilities", [])),
        technologies=_dedupe(sections.get("technologies", [])),
        work_modes=extract_work_modes(soup, html, ld),
    )


def work_modes_from_html(html: str) -> list[str]:
    """Sam tryb pracy ze strony oferty (np. do uzupełnienia starszych ofert z cache)."""
    soup = BeautifulSoup(html, "html.parser")
    return extract_work_modes(soup, html, _from_json_ld(soup))


EXTRACTION_PROMPT = """\
Poniżej jest tekst strony z ofertą pracy. Wyciągnij z niego dane oferty.

Zasady:
- Przepisuj punkty z oferty, nie dopisuj niczego, czego w tekście nie ma.
- requirements: wymagania wobec kandydata (punkty „mile widziane” z dopiskiem
  „(mile widziane)”), responsibilities: obowiązki, technologies: nazwy technologii
  i narzędzi wymienione w ofercie.
- language: „pl”, jeśli oferta jest po polsku, „en”, jeśli po angielsku.
- work_modes: tryb pracy podany w ofercie: „office” (stacjonarna, biuro, on-site),
  „hybrid” (hybrydowa), „remote” (zdalna); kilka, jeśli oferta podaje kilka.
- Pomiń benefity, opis firmy, klauzule RODO i stopkę portalu.
- Gdy czegoś nie ma, zostaw pustą listę albo null.

Tekst strony:
<<<
{text}
>>>
"""


def extract_with_ai(html: str, settings: Settings) -> OfferDetails:
    text = visible_text(html)[:MAX_TEXT_FOR_AI]
    return run_claude(EXTRACTION_PROMPT.format(text=text), OfferDetails, settings=settings)


# --- uzupełnianie ofert ------------------------------------------------------------------


def apply_details(offer: Offer, details: OfferDetails) -> Offer:
    """Uzupełnia ofertę danymi ze strony; dane z maila zostają, gdy strona ich nie ma."""
    offer.company = offer.company or details.company
    offer.locations = offer.locations or details.locations
    offer.requirements = details.requirements or offer.requirements
    offer.responsibilities = details.responsibilities or offer.responsibilities
    offer.technologies = details.technologies or offer.technologies
    offer.language = details.language or offer.language or "pl"
    offer.work_modes = sort_modes(details.work_modes) or offer.work_modes
    return offer


@dataclass
class EnrichResult:
    complete: list[Offer] = field(default_factory=list)
    incomplete: list[Offer] = field(default_factory=list)
    errors: dict[int, str] = field(default_factory=dict)  # offer.id → komunikat
    fetched: int = 0  # ile stron pobrano z sieci (reszta z cache)


class OfferPageService:
    """Pobiera i odczytuje strony ofert. Wstrzykiwalny ``fetcher`` ułatwia testy."""

    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: Fetcher | None = None,
        limiter: RateLimiter | None = None,
        use_ai: bool | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.fetcher = fetcher or http_fetch
        self.limiter = limiter or RateLimiter(settings.offer_fetch_delay)
        self.cache = PageCache(settings)
        self.use_ai = settings.offer_ai_extraction if use_ai is None else use_ai
        self.log = log or (lambda _msg: None)
        self.fetched = 0

    def get_html(self, offer: Offer) -> str:
        cached = self.cache.get(offer.source, offer.external_id)
        if cached is not None:
            return cached
        if not offer.url:
            raise FetchError("Oferta nie ma adresu strony.")
        self.limiter.wait()
        url = offer.url
        html = call_with_deadline(
            lambda: self.fetcher(url, self.settings),
            self.settings.offer_fetch_deadline,
            f"Strona oferty {url}",
        )
        self.fetched += 1
        self.cache.put(offer.source, offer.external_id, html)
        return html

    def details(self, offer: Offer, html: str | None = None) -> OfferDetails:
        html = self.get_html(offer) if html is None else html
        details = extract_from_html(html)
        if not details.has_content and self.use_ai:
            timeout = self.settings.offer_ai_timeout
            self.log(f"strona bez sekcji wymagań, odczyt przez AI (do {timeout} s)...")
            # Przy pobieraniu wielu ofert jedno wywołanie, bez ponowień: oferta bez
            # odczytu zostaje „niepełna”, a pobieranie idzie dalej.
            ai_settings = self.settings.model_copy(
                update={"claude_timeout": timeout, "claude_retries": 0}
            )
            ai = extract_with_ai(html, ai_settings)
            details = ai.model_copy(
                update={
                    "company": ai.company or details.company,
                    "title": ai.title or details.title,
                    "language": ai.language or details.language,
                    "work_modes": details.work_modes or ai.work_modes,
                }
            )
        return details

    def enrich(self, offer: Offer) -> Offer:
        """Uzupełnia jedną ofertę; błąd → ``incomplete`` z danymi z maila."""
        html: str | None = None
        try:
            html = self.get_html(offer)
            details = self.details(offer, html)
        except (FetchError, ClaudeError) as exc:
            offer.incomplete = True
            if html is not None and not offer.description:
                offer.description = page_digest(html) or None
            raise FetchError(str(exc)) from exc
        apply_details(offer, details)
        offer.incomplete = not details.has_content
        # Niepełna oferta: zapisujemy oczyszczoną treść strony do skopiowania z panelu.
        offer.description = (page_digest(html) or None) if offer.incomplete else None
        offer.fetched_at = datetime.now(UTC)
        return offer

    def enrich_all(self, session: Session, offers: list[Offer]) -> EnrichResult:
        result = EnrichResult()
        for offer in offers:
            try:
                self.enrich(offer)
            except FetchError as exc:
                result.errors[offer.id or 0] = str(exc)
            session.add(offer)
            session.commit()  # zapis po każdej ofercie: przerwanie nie gubi postępu
            (result.incomplete if offer.incomplete else result.complete).append(offer)
        result.fetched = self.fetched
        return result
