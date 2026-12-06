"""Linki w CV: przy projektach tylko repozytoria, bez działających aplikacji i dem.

Reguła Dominika: w CV nie pokazujemy adresów działających aplikacji (pole
``**Produkcyjnie:**`` w profilu), tylko linki do repozytoriów (GitHub, GitLab).
Dodatkowo linki pod zablokowanymi domenami (domyślnie ``vh.net.pl``, hosting
strony CV) nie trafiają nigdzie do CV, także do kontaktu.

Listy domen są w ustawieniach (``cv_link_allowed_domains``,
``cv_link_blocked_domains``). Reguła jest wymuszana deterministycznie: generator
nie wstawia innych linków, walidator zgłasza je w blokach i w tekście CV.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from cv_app.config import Settings
from cv_app.cv_blocks import CVBlocks
from cv_app.profile import Profile

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)


def short_url(url: str) -> str:
    """„https://www.github.com/x/” → „github.com/x”."""
    return re.sub(r"^https?://(www\.)?", "", url.strip()).rstrip("/")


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


def project_link_for(link: str | None, settings: Settings) -> str | None:
    """Skrócony link repozytorium albo None, gdy adres nie jest dozwolony."""
    if link and is_allowed_project_link(link, settings):
        return short_url(link)
    return None


def forbidden_addresses(profile: Profile, settings: Settings) -> list[str]:
    """Adresy z profilu, których nie wolno pokazać w CV (małe litery, bez protokołu).

    To hosty działających aplikacji (``**Produkcyjnie:**``), linki projektów spoza
    repozytoriów i adresy z kontaktu pod zablokowaną domeną (np. strona CV).
    """
    out: list[str] = []

    def add(address: str) -> None:
        address = address.lower()
        if "." in address and address not in out:
            out.append(address)

    for project in profile.projects:
        for url in (project.production or "").split():
            add(host(url))
        if project.link and not is_allowed_project_link(project.link, settings):
            add(short_url(project.link))
    c = profile.contact
    for url in (c.github, c.gitlab, c.linkedin, c.website):
        if url and is_blocked(url, settings):
            add(host(url))
    return out


def links_in_text(text: str, profile: Profile, settings: Settings) -> list[str]:
    """Zakazane adresy (hosty) znalezione w tekście CV."""
    lowered = text.lower()
    found = [
        name
        for name in forbidden_addresses(profile, settings)
        if re.search(rf"(?<![\w.@/-])(?:www\.)?{re.escape(name)}(?![\w-])", lowered)
    ]
    for domain in settings.cv_link_blocked_domains:
        domain = domain.strip().lower()
        pattern = rf"(?<![\w.@/-])(?:[\w-]+\.)*{re.escape(domain)}(?![\w-])"
        for m in re.finditer(pattern, lowered):
            address = m.group(0).removeprefix("www.")
            if not any(address in f or f in address for f in found):
                found.append(address)
    return found


def bad_project_links(blocks: CVBlocks, settings: Settings) -> list[tuple[str, str]]:
    """Projekty z linkiem, który nie jest dozwolonym repozytorium: (nazwa, link)."""
    return [
        (p.name, p.link)
        for p in blocks.projects
        if p.link and not is_allowed_project_link(p.link, settings)
    ]


def strip_links(blocks: CVBlocks, settings: Settings) -> CVBlocks:
    """Kopia bloków bez niedozwolonych linków przy projektach."""
    projects = [
        p
        if not p.link or is_allowed_project_link(p.link, settings)
        else p.model_copy(update={"link": None})
        for p in blocks.projects
    ]
    return blocks.model_copy(update={"projects": projects})
