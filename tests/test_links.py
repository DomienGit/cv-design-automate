"""Linki w CV: tylko repozytoria przy projektach, bez aplikacji i domeny vh.net.pl."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_cv_library import blocks

from cv_app.links import host, is_allowed_project_link, is_blocked, strip_links
from cv_app.profile import load_profile
from cv_app.render import contact_items

FIXTURES = Path(__file__).parent / "fixtures" / "profile_sample"


@pytest.fixture
def profile(settings):
    shutil.copytree(FIXTURES, settings.notes_dir)
    about = settings.notes_dir / "O mnie.md"
    about.write_text(
        about.read_text(encoding="utf-8").replace(
            "Strona CV: https://example.com", "Strona CV: https://vh00001.vh.net.pl"
        ),
        encoding="utf-8",
    )
    return load_profile(settings)


def test_host_and_domains(settings):
    assert host("https://www.GitHub.com/x/y") == "github.com"
    assert host("omega.duckdns.org:8443") == "omega.duckdns.org"
    assert is_allowed_project_link("https://github.com/example/infra", settings)
    assert is_allowed_project_link("gitlab.com/example/devlog", settings)
    assert not is_allowed_project_link("faktury.example.com", settings)
    assert not is_allowed_project_link("https://github.com.evil.io/x", settings)
    assert is_blocked("https://vh00001.vh.net.pl", settings)
    assert is_blocked("vh.net.pl/cv", settings)
    assert not is_blocked("https://vhnet.pl", settings)


def test_contact_drops_blocked_domain(profile, settings):
    texts = [i.text for i in contact_items(profile.contact, settings)]
    assert "github.com/example" in texts
    assert not any("vh.net.pl" in t for t in texts)


def test_strip_links_keeps_only_repositories(settings):
    cv = blocks()
    cv.projects[0] = cv.projects[0].model_copy(update={"link": "github.com/example/infra"})
    cv.projects[1] = cv.projects[1].model_copy(update={"link": "faktury.example.com"})
    out = strip_links(cv, settings)
    assert out.projects[0].link == "github.com/example/infra"
    assert out.projects[1].link is None


def test_settings_change_domains(profile, settings):
    custom = settings.model_copy(update={"cv_link_allowed_domains": ["github.com"]})
    assert not is_allowed_project_link("gitlab.com/example/x", custom)
