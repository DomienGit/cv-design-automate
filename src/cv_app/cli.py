"""Punkt wejścia: ``uv run cv-app``."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import threading
import webbrowser

import uvicorn

from cv_app.app import create_app
from cv_app.config import Settings


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="cv-app", description="Uruchamia lokalny panel ofert pracy i doboru CV."
    )
    parser.add_argument("--port", type=int, help="port panelu (domyślnie z ustawień)")
    parser.add_argument(
        "--no-browser", action="store_true", help="nie otwieraj panelu w przeglądarce"
    )
    parser.add_argument(
        "--gmail-check",
        action="store_true",
        help="zaloguj do Gmaila (tylko odczyt) i pokaż oferty z ostatnich dni, bez panelu",
    )
    parser.add_argument(
        "--offers-check",
        action="store_true",
        help="pobierz oferty z Gmaila, odfiltruj, pobierz ich strony i zapisz w bazie",
    )
    parser.add_argument(
        "--cv-match",
        action="store_true",
        help="dobierz od nowa CV z biblioteki dla wszystkich ofert (bez ręcznie wybranych)",
    )
    return parser.parse_args(argv)


def build_settings(args: argparse.Namespace) -> Settings:
    overrides: dict[str, object] = {}
    if args.port is not None:
        overrides["port"] = args.port
    if args.no_browser:
        overrides["open_browser"] = False
    return Settings(**overrides)


def gmail_check(settings: Settings) -> int:
    """Logowanie do Gmaila i podgląd ofert; nie zmienia stanu synchronizacji."""
    from datetime import UTC, datetime, timedelta

    from cv_app.gmail import GmailError, build_service, fetch_messages, load_credentials
    from cv_app.portals import offers_from_mail

    try:
        service = build_service(load_credentials(settings, interactive=True))
        after = datetime.now(UTC) - timedelta(days=settings.fetch_days_back)
        messages = fetch_messages(service, settings.senders, after)
    except GmailError as exc:
        print(f"Gmail: {exc}")
        return 1
    print(
        f"Maile od {', '.join(settings.senders)} z {settings.fetch_days_back} dni: {len(messages)}"
    )
    for message in messages:
        offers = offers_from_mail(message)
        day = message.date.strftime("%Y-%m-%d") if message.date else "?"
        print(f"\n{day}  {message.subject}  ({len(offers)} ofert)")
        for offer in offers:
            where = ", ".join(offer.locations)
            print(f"  - {offer.title} | {offer.company or '?'} | {where}")
    return 0


def offers_check(settings: Settings) -> int:
    """Gmail → filtr trafności i deduplikacja → strony ofert → baza. Bez panelu."""
    from cv_app.db import init_db, make_engine
    from cv_app.pipeline import PipelineError, fetch_offers

    engine = make_engine(settings)
    init_db(engine)
    try:
        fetch_offers(settings, engine)
    except PipelineError as exc:
        print(exc)
        return 1
    finally:
        engine.dispose()
    return 0


def cv_match(settings: Settings) -> int:
    """Biblioteka gotowych CV → najlepiej pasujące CV dla każdej oferty (bez AI)."""
    from cv_app.db import init_db, make_engine
    from cv_app.pipeline import assign_cvs

    engine = make_engine(settings)
    init_db(engine)
    try:
        assign_cvs(settings, engine, rematch=True)
    finally:
        engine.dispose()
    return 0


GRACEFUL_SHUTDOWN_SECONDS = 3


def open_browser_later(url: str, delay: float = 1.0) -> threading.Thread:
    """Otwiera kartę chwilę po starcie serwera, w wątku-demonie.

    ``webbrowser.open`` potrafi czekać, aż przeglądarka się zamknie (np. gdy zmienna
    ``BROWSER`` wskazuje zwykłą komendę). Zwykły wątek blokowałby wtedy wyjście
    z programu po Ctrl+C, a port zostawałby zajęty.
    """

    def run() -> None:
        threading.Event().wait(delay)
        with contextlib.suppress(Exception):  # brak przeglądarki nie może psuć panelu
            webbrowser.open(url)

    thread = threading.Thread(target=run, name="open-browser", daemon=True)
    thread.start()
    return thread


def exit_if_threads_linger() -> None:
    """Kończy proces od razu, jeśli po zatrzymaniu serwera wiszą zwykłe wątki.

    Python przy wyjściu czeka na wszystkie wątki, które nie są demonami (np. wątek
    biblioteki zablokowany na sieci). Serwer jest już zamknięty, a baza zamknięta
    w ``lifespan``, więc nie ma na co czekać: wychodzimy bez czekania na nie.
    """
    lingering = [
        t for t in threading.enumerate() if t is not threading.main_thread() and not t.daemon
    ]
    if lingering:
        names = ", ".join(t.name for t in lingering)
        print(f"Zamykam mimo działających wątków: {names}", file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    settings = build_settings(args)
    if args.gmail_check:
        raise SystemExit(gmail_check(settings))
    if args.offers_check:
        raise SystemExit(offers_check(settings))
    if args.cv_match:
        raise SystemExit(cv_match(settings))
    app = create_app(settings)

    if settings.open_browser:
        open_browser_later(settings.panel_url)

    print(f"Panel CV: {settings.panel_url}  (Ctrl+C kończy pracę)")
    try:
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_level="info",
            # Po Ctrl+C nie czekaj w nieskończoność na otwarte połączenia przeglądarki.
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
        )
    except KeyboardInterrupt:
        pass  # uvicorn po zamknięciu ponawia Ctrl+C; to zwykłe zakończenie pracy
    finally:
        exit_if_threads_linger()
    print("Panel zamknięty.")


if __name__ == "__main__":
    main()
