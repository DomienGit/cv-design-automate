"""Punkt wejścia: ``uv run cv-app``."""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import socket
import sys
import threading
import webbrowser
from collections.abc import Callable
from typing import TextIO

import uvicorn

from cv_app.app import EXIT_WATCHDOG_SECONDS, PACKAGE_DIR, create_app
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
    parser.add_argument(
        "--reload",
        action="store_true",
        help="przeładowuj panel samoczynnie po zmianie kodu lub szablonów (do pracy nad aplikacją)",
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
    if not port_is_free(settings.host, settings.port):
        print(
            f"Port {settings.port} jest zajęty, pewnie działa jeszcze poprzedni panel.\n"
            f"Zamknij go (np. `fuser -k {settings.port}/tcp`) albo uruchom z --port."
        )
        raise SystemExit(1)

    if settings.open_browser:
        open_browser_later(settings.panel_url)

    if args.reload:
        # Proces potomny czyta ustawienia sam; port z --port przekazujemy przez zmienną.
        os.environ["CV_APP_PORT"] = str(settings.port)
        app: object = "cv_app.app:create_panel_app"
        extra: dict[str, object] = {
            "factory": True,
            "reload": True,
            "reload_dirs": [str(PACKAGE_DIR)],
            "reload_includes": ["*.py", "*.html", "*.css"],
        }
        print(f"Panel CV: {settings.panel_url}  (przeładowanie po zmianach)")
    else:
        app = create_app(settings, exit_after_shutdown=EXIT_WATCHDOG_SECONDS)
        extra = {}
        print(f"Panel CV: {settings.panel_url}")
    if listen_for_quit(sys.stdin) is not None:
        print("Zamykanie: wpisz q i Enter (albo Ctrl+D lub Ctrl+C).")
    else:
        print("Zamykanie: Ctrl+C.")
    try:
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_level="info",
            # Po Ctrl+C nie czekaj w nieskończoność na otwarte połączenia przeglądarki.
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
            **extra,
        )
    except KeyboardInterrupt:
        pass  # uvicorn po zamknięciu ponawia Ctrl+C; to zwykłe zakończenie pracy
    finally:
        exit_if_threads_linger()
    print("Panel zamknięty.")


QUIT_WORDS = frozenset({"q", "quit", "exit", "koniec"})


def stop_server() -> None:
    """Zamyka panel tak, jak zrobiłoby to Ctrl+C (sygnał trafia do głównego wątku)."""
    os.kill(os.getpid(), signal.SIGINT)


def listen_for_quit(
    stream: TextIO, stop: Callable[[], None] = stop_server
) -> threading.Thread | None:
    """Czyta polecenia z terminala: ``q`` + Enter albo Ctrl+D zamyka panel.

    Ctrl+C bywa w terminalu przypisane do kopiowania, więc to drugi sposób.
    Działa tylko, gdy wejście to terminal (inaczej koniec wejścia od razu by zamykał).
    """
    try:
        interactive = stream.isatty()
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        return None

    def run() -> None:
        try:
            for line in stream:
                if line.strip().lower() in QUIT_WORDS:
                    break
                if line.strip():
                    print("Nieznane polecenie. Żeby zamknąć panel, wpisz q i Enter.")
        except (OSError, ValueError):
            return  # wejście zamknięte inaczej niż przez Ctrl+D: nie zamykaj panelu
        stop()

    thread = threading.Thread(target=run, name="quit-listener", daemon=True)
    thread.start()
    return thread


def port_is_free(host: str, port: int) -> bool:
    """Sprawdza, czy można zająć port (z tą samą opcją co uvicorn)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


if __name__ == "__main__":
    main()
