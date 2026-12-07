"""Niepełne oferty: treść strony bez AI i tekst do skopiowania w panelu."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from cv_app.app import create_app
from cv_app.claude_client import ClaudeError, FakeClaude, use_runner
from cv_app.db import init_db, make_engine
from cv_app.jobs import JobRunner
from cv_app.models import Offer
from cv_app.offer_brief import offer_brief
from cv_app.offer_page import OfferPageService, PageCache, RateLimiter, page_digest
from cv_app.pipeline import backfill_incomplete

FIXTURES = Path(__file__).parent / "fixtures" / "offers"


def page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def session(settings):
    engine = make_engine(settings)
    init_db(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def make_offer(session: Session, external_id: str = "1", **kw) -> Offer:
    offer = Offer(
        source="pracuj",
        external_id=external_id,
        title=kw.pop("title", "Specjalista IT"),
        url=kw.pop("url", f"https://www.pracuj.pl/praca/x,oferta,{external_id}"),
        **kw,
    )
    session.add(offer)
    session.commit()
    session.refresh(offer)
    return offer


def service(settings, pages: dict[str, str], **kw) -> OfferPageService:
    return OfferPageService(
        settings,
        fetcher=lambda url, s: pages[url],
        limiter=RateLimiter(0, sleep=lambda _s: None),
        **kw,
    )


# --- page_digest --------------------------------------------------------------------


def test_digest_keeps_offer_content_and_drops_noise():
    text = page_digest(page("noisy_offer.html"))
    lines = text.splitlines()
    assert lines[0] == "## Specjalista IT"
    assert "Przykładowa Firma" in lines  # spany w jednym bloku = jedna linia
    assert "Szukamy osoby do wsparcia zespołu infrastruktury." in lines
    assert "## O projekcie" in lines and "Migrujemy serwery do chmury AWS." in lines
    assert "Codzienna praca" in lines
    assert "Dbać o stacje robocze i sieć." in lines and "Pomagać użytkownikom." in lines
    assert "- Umowę o pracę" in lines and "- Pakiet medyczny" in lines
    for noise in ("cookies", "Akceptuję", "Zaloguj", "Podobne oferty", "©", "Aplikuj", "__STATE__"):
        assert noise not in text


def test_digest_prefers_json_ld_description():
    description = (
        "<p>Dołącz do zespołu, który utrzymuje platformę dla klientów z całej Europy.</p>"
        "<h3>O roli</h3><p>Będziesz rozwijać automatyzację wdrożeń i monitoring.</p>"
        "<h3>Oferujemy</h3><ul><li>Pracę zdalną</li><li>Budżet szkoleniowy</li></ul>"
    )
    ld = {"@type": "JobPosting", "title": "DevOps", "description": description}
    html = (
        '<html><body><script type="application/ld+json">'
        + json.dumps(ld)
        + "</script><main><p>Menu portalu i inne oferty</p></main></body></html>"
    )
    text = page_digest(html)
    assert "## O roli" in text and "- Budżet szkoleniowy" in text
    assert "Menu portalu" not in text


def test_digest_is_truncated_on_line_boundary():
    html = "<main>" + "".join(f"<p>Akapit numer {i} z treścią oferty.</p>" for i in range(500))
    text = page_digest(html + "</main>", max_chars=300)
    assert len(text) <= 300 + 10 and text.endswith("[…]")
    assert all(line.startswith("Akapit") for line in text.splitlines()[:-1])


def test_digest_of_empty_page():
    assert page_digest("<html><body><script>x()</script></body></html>") == ""


# --- zapis przy pobieraniu ------------------------------------------------------------


def test_incomplete_offer_gets_page_text(session, settings):
    offer = make_offer(session, "1")
    svc = service(settings, {offer.url: page("noisy_offer.html")}, use_ai=False)
    svc.enrich(offer)
    assert offer.incomplete
    assert offer.description and "Migrujemy serwery do chmury AWS." in offer.description


def test_ai_error_still_keeps_page_text(session, settings):
    offer = make_offer(session, "2")
    settings = settings.model_copy(update={"claude_retries": 0})
    svc = service(settings, {offer.url: page("noisy_offer.html")})
    with use_runner(FakeClaude([ClaudeError("limit")])):
        result = svc.enrich_all(session, [offer])
    assert result.incomplete == [offer] and offer.id in result.errors
    assert "Migrujemy serwery" in (offer.description or "")


def test_complete_offer_has_no_page_text(session, settings):
    offer = make_offer(session, "3", description="stara treść")
    svc = service(settings, {offer.url: page("pracuj_offer.html")}, use_ai=False)
    svc.enrich(offer)
    assert not offer.incomplete and offer.description is None


def test_backfill_incomplete_from_cache(session, settings):
    old = make_offer(session, "4", incomplete=True)
    fixable = make_offer(session, "6", incomplete=True)
    done = make_offer(session, "5", incomplete=False)
    cache = PageCache(settings)
    cache.put("pracuj", "4", page("noisy_offer.html"))
    cache.put("pracuj", "5", page("noisy_offer.html"))
    cache.put("pracuj", "6", page("paragraph_headings_offer.html"))
    logs: list[str] = []
    assert backfill_incomplete(settings, session, logs.append) == 2
    for offer in (old, fixable, done):
        session.refresh(offer)
    assert old.incomplete and "Migrujemy serwery" in old.description
    assert not fixable.incomplete and fixable.description is None
    assert "Utrzymanie serwerów," in fixable.responsibilities
    assert done.description is None
    assert len(logs) == 2 and backfill_incomplete(settings, session, logs.append) == 0


# --- tekst do skopiowania i panel -----------------------------------------------------


def test_offer_brief_has_key_information():
    offer = Offer(
        source="pracuj",
        external_id="1",
        title="Specjalista IT",
        company="Przykładowa Firma",
        locations=["Katowice", "Gliwice"],
        work_modes=["remote", "hybrid"],
        salary="8 000 zł",
        language="pl",
        url="https://example.com/oferta",
        technologies=["Linux", "AWS"],
        requirements=["Linux"],
        responsibilities=["Wsparcie użytkowników"],
        description="## O projekcie\nMigracja do AWS",
    )
    text = offer_brief(offer)
    assert text.startswith("Stanowisko: Specjalista IT\nFirma: Przykładowa Firma\n")
    assert "Lokalizacja: Katowice, Gliwice" in text
    assert "Tryb pracy: hybrydowy, zdalny" in text
    assert "Wynagrodzenie: 8 000 zł" in text and "Link: https://example.com/oferta" in text
    assert "Technologie: Linux, AWS" in text
    assert "Wymagania:\n- Linux" in text and "Obowiązki:\n- Wsparcie użytkowników" in text
    assert "Treść ze strony oferty:\n## O projekcie\nMigracja do AWS" in text


def test_offer_brief_minimal():
    offer = Offer(source="pracuj", external_id="1", title="Helpdesk")
    assert offer_brief(offer) == "Stanowisko: Helpdesk\n"


def test_panel_shows_copyable_brief(settings):
    with TestClient(create_app(settings, jobs=JobRunner(background=False))) as client:
        with Session(client.app.state.engine) as s:
            offer = Offer(
                source="pracuj",
                external_id="7",
                title="Specjalista IT",
                company="Firma <X>",
                incomplete=True,
                description="## O projekcie\nMigrujemy serwery do chmury AWS.",
            )
            s.add(offer)
            s.commit()
            s.refresh(offer)
            offer_id = offer.id
        html = client.get("/").text
        assert "Najważniejsze informacje (oferta niepełna)" in html
        assert "data-copy-brief" in html and "<textarea readonly" in html
        assert "Firma: Firma &lt;X&gt;" in html  # treść ze strony jest escapowana
        assert "Migrujemy serwery do chmury AWS." in html

        r = client.get(f"/api/offers/{offer_id}/brief")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
        assert r.text.startswith("Stanowisko: Specjalista IT\nFirma: Firma <X>")
        assert client.get("/api/offers/999/brief").status_code == 404


# --- sekcje z nagłówków pisanych akapitem ------------------------------------------------


def test_sections_from_paragraph_headings():
    from cv_app.offer_page import extract_from_html

    details = extract_from_html(page("paragraph_headings_offer.html"))
    assert details.requirements == [
        "Znajomość systemu Linux,",
        "Podstawy Dockera,",
        "Angielski na poziomie B1.",
        "Ansible (mile widziane)",
    ]
    assert details.responsibilities == ["Utrzymanie serwerów,", "Tworzenie dokumentacji."]
    assert details.has_content
    assert all("Umowę" not in item for item in details.requirements)


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (
            # Punkty jako „- ” w tekście, nagłówek bez dwukropka, sekcja benefitów na końcu.
            ["Zakres", "- Administracja Linux.", "- Monitoring.", "Oferujemy:", "- Karta"],
            {"responsibilities": ["Administracja Linux.", "Monitoring."]},
        ),
        (
            # Nagłówek angielski, punkty „·”, wymagania bez listy (same akapity).
            [
                "Key Responsibilities:",
                "· Resolve incidents",
                "What sets you apart:",
                "Experience with Linux",
                "Why join us?",
                "Great team",
            ],
            {"responsibilities": ["Resolve incidents"], "requirements": ["Experience with Linux"]},
        ),
        (
            # Nieznany tytuł zamyka sekcję z punktami („Tak o Ciebie zadbamy” = benefity).
            ["## Twoje zadania", "- Wsparcie", "Pakiet socjalny dla Ciebie", "- Karta"],
            {"responsibilities": ["Wsparcie"]},
        ),
        (
            # „Obowiązkowe” (No Fluff Jobs) to wymagania, nie obowiązki.
            ["## Obowiązkowe", "- Python", "## Required skills", "- Docker Junior"],
            {"requirements": ["Python"], "technologies": ["Docker"]},
        ),
        (
            # Opis firmy i akapity bez nagłówków nie są żadną sekcją.
            ["Jesteśmy firmą.", "Szukamy osoby do zespołu.", "Benefity:", "- Karta"],
            {},
        ),
    ],
)
def test_sections_from_lines(lines, expected):
    from cv_app.offer_page import _sections_from_lines

    assert _sections_from_lines(lines) == expected
