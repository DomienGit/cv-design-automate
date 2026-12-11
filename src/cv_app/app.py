"""Aplikacja FastAPI: panel (oferty z dobranym CV, biblioteka CV) i API zadań."""

import logging
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlmodel import Session, func, select

from cv_app import __version__
from cv_app.config import Settings, get_settings
from cv_app.cv_library import Matcher
from cv_app.db import init_db, make_engine
from cv_app.jobs import Job, JobBusy, JobFn, JobRunner
from cv_app.models import CV, Offer, OfferStatus
from cv_app.offer_brief import offer_brief
from cv_app.pipeline import (
    Log,
    PipelineError,
    assign_cvs,
    backfill_incomplete,
    backfill_work_modes,
    cv_pdf,
    fetch_offers,
    restore_offer,
    set_offer_cv,
)
from cv_app.portals import source_label
from cv_app.work_mode import WORK_MODE_LABELS, sort_modes

PACKAGE_DIR = Path(__file__).parent
logger = logging.getLogger("cv_app")
templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")


class CVChoice(BaseModel):
    key: str | None = None  # klucz CV z biblioteki; None = oferta bez CV


class AppliedChoice(BaseModel):
    applied: bool


class ReadChoice(BaseModel):
    read: bool


EXIT_WATCHDOG_SECONDS = 5.0


def exit_watchdog(seconds: float) -> threading.Thread:
    """Po zamknięciu aplikacji daje procesowi ``seconds`` na wyjście, potem go kończy.

    Python przy wyjściu czeka na zwykłe (nie-demonowe) wątki, np. bibliotek
    zablokowanych na sieci. Wtedy po Ctrl+C proces wisiałby z zajętym portem.
    Wątek jest demonem, więc przy normalnym wyjściu po prostu znika.
    """

    def run() -> None:
        time.sleep(seconds)
        print("Proces nie zakończył się sam, zamykam go.", file=sys.stderr, flush=True)
        os._exit(0)

    thread = threading.Thread(target=run, name="exit-watchdog", daemon=True)
    thread.start()
    return thread


def create_panel_app() -> FastAPI:
    """Fabryka dla uvicorna w trybie ``--reload``: ustawienia z env, strażnik wyjścia."""
    return create_app(exit_after_shutdown=EXIT_WATCHDOG_SECONDS)


def create_app(
    settings: Settings | None = None,
    *,
    jobs: JobRunner | None = None,
    exit_after_shutdown: float | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    jobs = jobs or JobRunner()
    engine = make_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_db(engine)
        if settings.backfill_on_start:
            # Tryb pracy starszych ofert z zapisanych stron: w tle, żeby nie opóźniać panelu.
            threading.Thread(
                target=backfill_in_background, name="backfill-work-modes", daemon=True
            ).start()
        yield
        engine.dispose()
        if exit_after_shutdown is not None:
            exit_watchdog(exit_after_shutdown)

    def backfill_in_background() -> None:
        try:
            with Session(engine) as session:
                backfill_work_modes(settings, session, lambda msg: logger.info(msg))
                backfill_incomplete(settings, session, lambda msg: logger.info(msg))
        except Exception:  # panel działa dalej; tryb uzupełni się przy pobieraniu ofert
            logger.exception("Nie udało się uzupełnić trybu pracy z zapisanych stron")

    app = FastAPI(title="CV app", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.jobs = jobs
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")

    def get_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    def offer_view(offer: Offer) -> dict[str, object]:
        data = offer.model_dump(mode="json")
        data["applied"] = offer.status == OfferStatus.APPLIED
        data["read"] = offer.read_at is not None
        data["cv_found"] = bool(offer.cv_key) and any(
            (settings.cv_library_dir / f"{offer.cv_key}{ext}").is_file()
            for ext in (".pdf", ".json", ".md", ".txt")
        )
        data["source_label"] = source_label(offer.source)
        data["work_modes"] = sort_modes(offer.work_modes)
        data["work_mode_labels"] = [WORK_MODE_LABELS[m] for m in data["work_modes"]]
        data["brief"] = offer_brief(offer)
        return data

    def list_offers(session: Session) -> dict[str, list[dict[str, object]]]:
        offers = session.exec(select(Offer).order_by(Offer.created_at.desc(), Offer.id.desc()))
        groups: dict[str, list[dict[str, object]]] = {"offers": [], "rejected": []}
        for offer in offers:
            if offer.status == OfferStatus.REJECTED:
                groups["rejected"].append(offer_view(offer))
            elif offer.status != OfferStatus.HIDDEN:
                groups["offers"].append(offer_view(offer))
        return groups

    def library_view(session: Session) -> dict[str, object]:
        """Biblioteka CV do zakładki „Gotowe CV”: pliki i liczba ofert z tym CV."""
        matcher = Matcher.load(settings)
        used: dict[str, int] = {}
        for key in session.exec(select(Offer.cv_key).where(Offer.status != OfferStatus.HIDDEN)):
            if key:
                used[key] = used.get(key, 0) + 1
        return {
            "cvs": [
                {
                    "key": cv.key,
                    "folder": cv.folder,
                    "language": cv.language,
                    "files": cv.files,
                    "has_pdf": cv.pdf is not None or cv.blocks is not None,
                    "offers": used.get(cv.key, 0),
                }
                for cv in sorted(matcher.cvs, key=lambda c: c.key)
            ],
            "warnings": matcher.warnings,
        }

    def start_job(kind: str, label: str, fn: JobFn) -> dict[str, object]:
        try:
            job = jobs.start(kind, label, fn)
        except JobBusy as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return job.view()

    def get_offer(session: Session, offer_id: int) -> Offer:
        offer = session.get(Offer, offer_id)
        if offer is None:
            raise HTTPException(status_code=404, detail=f"Nie ma oferty #{offer_id}.")
        return offer

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, session: Annotated[Session, Depends(get_session)]) -> HTMLResponse:
        current: Job | None = jobs.current
        groups = list_offers(session)
        # „Aplikuję” przenosi ofertę z zakładki Oferty do zakładki Zaaplikowane.
        active = [o for o in groups["offers"] if not o["applied"]]
        applied = [o for o in groups["offers"] if o["applied"]]
        work_modes = [
            {
                "code": mode.value,
                "label": label,
                "count": sum(mode.value in o["work_modes"] for o in active),
            }
            for mode, label in WORK_MODE_LABELS.items()
        ]
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "settings": settings.public_view(),
                "version": __version__,
                "job": current.view() if current else None,
                "work_modes": work_modes,
                "library": library_view(session),
                "unread_count": sum(not o["read"] for o in active),
                "offers": active,
                "applied": applied,
                "rejected": groups["rejected"],
            },
        )

    @app.get("/api/offers")
    def api_offers(session: Annotated[Session, Depends(get_session)]) -> dict[str, object]:
        return list_offers(session)

    @app.post("/api/offers/fetch")
    def api_fetch_offers() -> dict[str, object]:
        def run(log: Log) -> dict[str, object]:
            result = fetch_offers(settings, engine, log)
            return {"added": len(result.added), "rejected": len(result.rejected)}

        return start_job("fetch", "Pobieranie ofert z Gmaila", run)

    @app.post("/api/offers/{offer_id}/restore")
    def api_restore(
        offer_id: int, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        offer = get_offer(session, offer_id)
        return start_job(
            "restore",
            f"Przywracanie: {offer.title}",
            lambda log: restore_offer(settings, engine, offer_id, log),
        )

    @app.post("/api/offers/{offer_id}/delete")
    def api_delete(
        offer_id: int, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        # Oferta zostaje w bazie jako ukryta: przy kolejnym pobraniu z Gmaila deduplikacja
        # ją rozpozna i nie wróci na listę. Podgląd CV i raporty są kasowane z dysku.
        offer = get_offer(session, offer_id)
        if jobs.current is not None and jobs.current.status == "running":
            raise HTTPException(
                status_code=409, detail=f"Trwa już: {jobs.current.label}. Usuń ofertę po nim."
            )
        offer.status = OfferStatus.HIDDEN
        session.add(offer)
        session.commit()
        return {"deleted": offer_id}

    @app.get("/api/offers/{offer_id}/brief", response_class=PlainTextResponse)
    def api_brief(offer_id: int, session: Annotated[Session, Depends(get_session)]) -> str:
        """Najważniejsze informacje o ofercie jako tekst do wklejenia w narzędzie do CV."""
        return offer_brief(get_offer(session, offer_id))

    @app.post("/api/offers/{offer_id}/applied")
    def api_applied(
        offer_id: int, choice: AppliedChoice, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        offer = get_offer(session, offer_id)
        if offer.status not in (OfferStatus.NEW, OfferStatus.SELECTED, OfferStatus.APPLIED):
            raise HTTPException(status_code=409, detail="Ta oferta nie jest na liście ofert.")
        offer.status = OfferStatus.APPLIED if choice.applied else OfferStatus.NEW
        session.add(offer)
        session.commit()
        return {"id": offer_id, "applied": choice.applied}

    @app.post("/api/offers/{offer_id}/read")
    def api_read(
        offer_id: int, choice: ReadChoice, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        """Oznacza ofertę jako przeczytaną albo cofa to (znów nieprzeczytana)."""
        offer = get_offer(session, offer_id)
        if choice.read and offer.read_at is None:
            offer.read_at = datetime.now(UTC)
        elif not choice.read:
            offer.read_at = None
        session.add(offer)
        session.commit()
        return {"id": offer_id, "read": offer.read_at is not None}

    @app.post("/api/cv-match")
    def api_cv_match() -> dict[str, object]:
        def run(log: Log) -> dict[str, object]:
            return {"changed": assign_cvs(settings, engine, log, rematch=True)}

        return start_job("cv-match", "Dobór CV z biblioteki", run)

    @app.get("/api/offers/{offer_id}/cv-options")
    def api_cv_options(
        offer_id: int, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        """CV z biblioteki od najlepiej pasującego do oferty (do wyboru w panelu)."""
        offer = get_offer(session, offer_id)
        ranked = Matcher.load(settings).rank(offer)
        return {"current": offer.cv_key, "options": [c.summary() for c in ranked]}

    @app.post("/api/offers/{offer_id}/cv")
    def api_set_cv(
        offer_id: int, choice: CVChoice, session: Annotated[Session, Depends(get_session)]
    ) -> dict[str, object]:
        offer = get_offer(session, offer_id)
        try:
            set_offer_cv(settings, session, offer, choice.key or None)
        except PipelineError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"id": offer_id, "cv_key": offer.cv_key, "cv_score": offer.cv_score}

    def pdf_response(key: str) -> FileResponse:
        cv = Matcher.load(settings).get(key)
        if cv is None:
            raise HTTPException(status_code=404, detail=f"Nie ma CV „{key}” w bibliotece.")
        try:
            path = cv_pdf(settings, cv)
        except PipelineError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if path is None:
            raise HTTPException(status_code=404, detail=f"CV „{key}” nie ma pliku PDF.")
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=f"{Path(key).name}.pdf",
            content_disposition_type="inline",
        )

    @app.get("/offers/{offer_id}/cv.pdf")
    def offer_cv_pdf(
        offer_id: int, session: Annotated[Session, Depends(get_session)]
    ) -> FileResponse:
        offer = get_offer(session, offer_id)
        if not offer.cv_key:
            raise HTTPException(status_code=404, detail="Ta oferta nie ma przypisanego CV.")
        return pdf_response(offer.cv_key)

    @app.get("/library/{key:path}.pdf")
    def library_cv_pdf(key: str) -> FileResponse:
        return pdf_response(key)

    @app.get("/api/jobs/current")
    def api_current_job() -> dict[str, object] | None:
        return jobs.current.view() if jobs.current else None

    @app.get("/api/jobs/{job_id}")
    def api_job(job_id: int) -> dict[str, object]:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Nie ma takiego zadania.")
        return job.view()

    @app.get("/api/health")
    def health(session: Annotated[Session, Depends(get_session)]) -> dict[str, object]:
        offers = session.exec(select(func.count()).select_from(Offer)).one()
        cvs = session.exec(select(func.count()).select_from(CV)).one()
        return {"status": "ok", "version": __version__, "offers": offers, "cvs": cvs}

    @app.get("/api/settings")
    def read_settings() -> dict[str, object]:
        return settings.public_view()

    return app
