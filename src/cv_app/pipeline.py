"""Wspólne kroki dla CLI i panelu: pobranie ofert z Gmaila i dobór CV z biblioteki.

Każdy krok raportuje postęp przez ``log`` (w CLI: ``print``, w panelu: log zadania).
Błąd z komunikatem dla użytkownika to :class:`PipelineError`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from cv_app.config import Settings
from cv_app.models import Offer, OfferStatus
from cv_app.offer_page import OfferPageService
from cv_app.relevance import IngestResult

if TYPE_CHECKING:
    from cv_app.cv_library import LibraryCV, Matcher

Log = Callable[[str], None]


class PipelineError(Exception):
    """Błąd kroku z komunikatem dla użytkownika."""


def fetch_offers(
    settings: Settings,
    engine: Engine,
    log: Log = print,
    *,
    interactive: bool = True,
) -> IngestResult:
    """Gmail → filtr trafności i deduplikacja → strony ofert → baza."""
    from cv_app import gmail
    from cv_app.portals import offers_from_mail
    from cv_app.profile import ProfileError, load_profile
    from cv_app.relevance import ingest_mail_offers

    try:
        profile = load_profile(settings)
    except ProfileError as exc:
        log(f"Profil: {exc} (filtr działa bez reguł profilu)")
        profile = None

    with Session(engine) as session:
        backfill_work_modes(settings, session, log)  # także gdy Gmail zawiedzie

    log(f"Łączę z Gmailem, maile z ostatnich {settings.fetch_days_back} dni...")
    try:
        service = gmail.build_service(gmail.load_credentials(settings, interactive=interactive))
        after = datetime.now(UTC) - timedelta(days=settings.fetch_days_back)
        messages = gmail.fetch_messages(service, settings.senders, after)
    except gmail.GmailError as exc:
        raise PipelineError(f"Gmail: {exc}") from exc
    except Exception as exc:  # błędy sieci / API Google
        raise PipelineError(f"Gmail: nie udało się pobrać maili ({exc})") from exc
    mail_offers = [o for m in messages for o in offers_from_mail(m)]
    log(f"Maile: {len(messages)}, oferty w mailach: {len(mail_offers)}")

    with Session(engine, expire_on_commit=False) as session:
        result = ingest_mail_offers(session, mail_offers, settings, profile)
        log(result.summary)
        for offer in result.rejected:
            log(f"  odrzucona: {offer.title} ({offer.filter_reason})")

        pages = OfferPageService(settings, log=lambda msg: log(f"    {msg}"))
        total = len(result.added)
        if total:
            log(f"Pobieram strony {total} ofert (1 strona / {settings.offer_fetch_delay:g} s)...")
        for i, offer in enumerate(result.added, start=1):
            log(f"  {i}/{total} #{offer.id} {offer.title} | {offer.company or '?'}")
            error = enrich_offer(session, pages, offer)
            if error:
                log(f"    błąd: {error} (zostają dane z maila)")
            elif offer.incomplete:
                log("    niepełna: strona bez wymagań i obowiązków (treść strony do skopiowania)")
        backfill_work_modes(settings, session, log)
        backfill_incomplete(settings, session, log)
    if result.added:
        assign_cvs(settings, engine, log)
    return result


def backfill_work_modes(settings: Settings, session: Session, log: Log = print) -> int:
    """Uzupełnia tryb pracy ofert zapisanych wcześniej, z zapisanych stron (bez sieci).

    Oferty pobrane przed dodaniem trybu pracy mają pustą listę; ich strony zwykle są
    w cache, więc wystarczy je odczytać ponownie. Zwraca liczbę uzupełnionych ofert.
    """
    from cv_app.offer_page import PageCache, work_modes_from_html

    cache = PageCache(settings)
    updated = 0
    for offer in session.exec(select(Offer)).all():
        if offer.work_modes:
            continue
        path = cache.path(offer.source, offer.external_id)
        if not path.is_file():
            continue
        html = path.read_text(encoding="utf-8", errors="replace")
        modes = work_modes_from_html(html)
        if modes:
            offer.work_modes = modes
            session.add(offer)
            updated += 1
    if updated:
        session.commit()
        log(f"Tryb pracy uzupełniony z zapisanych stron: {updated} ofert")
    return updated


def backfill_incomplete(settings: Settings, session: Session, log: Log = print) -> int:
    """Niepełne oferty: ponowny odczyt zapisanych stron (bez sieci i bez AI).

    Gdy ekstrakcja (np. po dopisaniu nowych nagłówków) znajdzie teraz wymagania albo
    obowiązki, oferta przestaje być niepełna. W przeciwnym razie dostaje oczyszczoną
    treść strony do skopiowania z panelu. Zwraca liczbę uzupełnionych ofert.
    """
    from cv_app.offer_page import PageCache, apply_details, extract_from_html, page_digest

    cache = PageCache(settings)
    completed = described = 0
    query = select(Offer).where(Offer.incomplete == True)  # noqa: E712
    for offer in session.exec(query).all():
        path = cache.path(offer.source, offer.external_id)
        if not path.is_file():
            continue
        html = path.read_text(encoding="utf-8", errors="replace")
        details = extract_from_html(html)
        if details.has_content:
            apply_details(offer, details)
            offer.incomplete = False
            offer.description = None
            completed += 1
        elif not offer.description and (digest := page_digest(html)):
            offer.description = digest
            described += 1
        else:
            continue
        session.add(offer)
    if completed or described:
        session.commit()
    if completed:
        log(f"Niepełne oferty uzupełnione z zapisanych stron: {completed}")
    if described:
        log(f"Treść stron niepełnych ofert do skopiowania: {described}")
    return completed + described


def enrich_offer(session: Session, pages: OfferPageService, offer: Offer) -> str | None:
    """Pobiera stronę jednej oferty i zapisuje ją od razu. Zwraca komunikat błędu."""
    from cv_app.offer_page import FetchError

    error = None
    try:
        pages.enrich(offer)
    except FetchError as exc:
        error = str(exc)
    session.add(offer)
    session.commit()  # zapis po każdej ofercie: przerwanie nie gubi postępu
    return error


def restore_offer(settings: Settings, engine: Engine, offer_id: int, log: Log = print) -> None:
    """Przywraca ofertę odrzuconą przez filtr i pobiera jej stronę."""
    from cv_app.relevance import restore_rejected

    with Session(engine, expire_on_commit=False) as session:
        offer = session.get(Offer, offer_id)
        if offer is None:
            raise PipelineError(f"Nie ma oferty #{offer_id} w bazie.")
        restore_rejected(session, offer)
        log(f"Przywrócono: {offer.title}. Pobieram stronę oferty...")
        error = enrich_offer(session, OfferPageService(settings), offer)
        if error:
            log(f"  błąd: {error} (zostają dane z maila)")
        else:
            log("  strona odczytana")


# --- dobór CV z biblioteki ---------------------------------------------------------------

VISIBLE = (OfferStatus.NEW, OfferStatus.SELECTED, OfferStatus.APPLIED)


def assign_cvs(
    settings: Settings,
    engine: Engine,
    log: Log = print,
    *,
    rematch: bool = False,
    matcher: Matcher | None = None,
) -> int:
    """Przypisuje ofertom najlepiej pasujące CV z biblioteki (deterministycznie, bez AI).

    Domyślnie tylko ofertom bez CV; ``rematch`` liczy od nowa wszystkie (np. po dodaniu
    CV do biblioteki). CV wybranego ręcznie w panelu nie zmienia. Zwraca liczbę ofert,
    którym zmieniło się przypisane CV.
    """
    from cv_app.cv_library import Matcher

    matcher = matcher or Matcher.load(settings)
    for warning in matcher.warnings:
        log(f"  biblioteka: {warning}")
    log(f"Biblioteka CV ({settings.cv_library_dir}): {len(matcher.cvs)} CV")
    if not matcher.cvs:
        log("Brak CV w bibliotece: dodaj pliki PDF (albo .json/.md) do folderu biblioteki.")
    changed = 0
    with Session(engine) as session:
        offers = session.exec(select(Offer).where(col(Offer.status).in_(VISIBLE))).all()
        for offer in offers:
            if offer.cv_manual or (offer.cv_key and not rematch):
                continue
            best = matcher.best(offer)
            key, score = (best.cv.key, best.score) if best else (None, None)
            if (key, score) == (offer.cv_key, offer.cv_score):
                continue
            offer.cv_key, offer.cv_score = key, score
            session.add(offer)
            changed += 1
            if best:
                log(f"  #{offer.id} {offer.title}: {key} ({score}%)")
        session.commit()
    log(f"Dobrano CV dla {changed} ofert.")
    return changed


def set_offer_cv(settings: Settings, session: Session, offer: Offer, key: str | None) -> None:
    """Ręczny wybór CV dla oferty (``None`` = bez CV); ponowny dobór go nie nadpisze."""
    from cv_app.cv_library import Matcher

    score = None
    if key:
        matcher = Matcher.load(settings)
        candidate = next((c for c in matcher.rank(offer) if c.cv.key == key), None)
        if candidate is None:
            raise PipelineError(f"Nie ma CV „{key}” w bibliotece.")
        score = candidate.score
    offer.cv_key, offer.cv_score, offer.cv_manual = key, score, True
    session.add(offer)
    session.commit()


def cv_pdf(settings: Settings, cv: LibraryCV) -> Path | None:
    """PDF CV z biblioteki; dla samego JSON z blokami renderuje PDF raz (cache w data_dir).

    Dla samego .md/.txt bez PDF zwraca ``None``.
    """
    if cv.pdf is not None:
        return cv.pdf
    if cv.blocks is None or cv.source is None:
        return None
    from cv_app import render
    from cv_app.profile import ProfileError, load_profile

    out = settings.data_dir / "library-pdf" / f"{cv.key}.pdf"
    if out.is_file() and out.stat().st_mtime >= cv.source.stat().st_mtime:
        return out
    try:
        profile = load_profile(settings)
        html = render.render_html(cv.blocks, render.build_context(profile, settings), settings)
        render.render_pdf(html, out, settings)
    except (ProfileError, render.RenderError) as exc:
        raise PipelineError(f"Nie udało się zrobić PDF z {cv.source.name}: {exc}") from exc
    return out
