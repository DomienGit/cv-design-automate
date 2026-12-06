"""Linki w CV: przy projektach tylko repozytoria, bez działających aplikacji i dem.

Reguła Dominika: w CV nie pokazujemy adresów działających aplikacji (pole
``**Produkcyjnie:**`` w profilu), tylko linki do repozytoriów (GitHub, GitLab).
Dodatkowo linki pod zablokowanymi domenami (domyślnie ``vh.net.pl``, hosting
strony CV) nie trafiają nigdzie do CV, także do kontaktu.

Listy domen są w ustawieniach (``cv_link_allowed_domains``,
``cv_link_blocked_domains``). Przy renderze CV z bloków (JSON z biblioteki)
niedozwolone linki są usuwane, a kontakt pomija zablokowane domeny.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from cv_app.config import Settings
from cv_app.cv_blocks import CVBlocks

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)


def host(url: str) -> str:
    """Nazwa hosta z adresu z protokołem lub bez (małe litery, bez „www.” i portu)."""
    url = url.strip()
    if not _SCHEME.match(url):
        url = "//" + url
    name = (urlsplit(url).hostname or "").lower()
    return name.removeprefix("www.")


def _under(name: str, domains: Iterable[str]) -> bool:
    for domain in domains:
        domain = domain.strip().lower().lstrip(".").removeprefix("www.")
        if domain and (name == domain or name.endswith("." + domain)):
            return True
    return False


def is_blocked(url: str, settings: Settings) -> bool:
    return _under(host(url), settings.cv_link_blocked_domains)


def is_allowed_project_link(url: str, settings: Settings) -> bool:
    """Czy adres może stać przy projekcie: repozytorium i nie zablokowana domena."""
    name = host(url)
    return (
        bool(name)
        and _under(name, settings.cv_link_allowed_domains)
        and not _under(name, settings.cv_link_blocked_domains)
    )


def strip_links(blocks: CVBlocks, settings: Settings) -> CVBlocks:
    """Kopia bloków bez niedozwolonych linków przy projektach."""
    projects = [
        p
        if not p.link or is_allowed_project_link(p.link, settings)
        else p.model_copy(update={"link": None})
        for p in blocks.projects
    ]
    return blocks.model_copy(update={"projects": projects})
