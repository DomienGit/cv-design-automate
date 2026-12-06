"""Linki w CV: tylko repozytoria przy projektach, bez aplikacji i domeny vh.net.pl."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_validator import blocks

from cv_app.cv_blocks import ProjectBlock
from cv_app.links import (
    forbidden_addresses,
    host,
    is_allowed_project_link,
    is_blocked,
    links_in_text,
    strip_links,
)
from cv_app.profile import load_profile
from cv_app.render import contact_items
from cv_app.validator import validate, validate_text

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


def test_forbidden_addresses(profile, settings):
    found = forbidden_addresses(profile, settings)
    assert "faktury.example.com" in found  # „Produkcyjnie”
    assert "example.com/sieciak-api" in found  # link spoza repozytoriów
    assert "vh00001.vh.net.pl" in found  # strona CV pod zablokowaną domeną
    assert "github.com/example" not in found


def test_links_in_text(profile, settings):
    text = (
        "Aplikacja działa na faktury.example.com, CV: www.vh00001.vh.net.pl, mail jan@example.com"
    )
    assert links_in_text(text, profile, settings) == ["faktury.example.com", "vh00001.vh.net.pl"]
    assert links_in_text("Kod: github.com/example/faktury", profile, settings) == []


def test_validator_flags_links(profile, settings):
    cv = blocks()
    cv.projects[1] = ProjectBlock(
        name="Faktury AI",
        link="faktury.example.com",
        tags=["Flask"],
        points=["Zbudowałem z użyciem narzędzi AI system faktur", "Demo: faktury.example.com"],
    )
    found = [v for v in validate(cv, profile, settings) if v.rule == "links"]
    assert len(found) == 2
    assert "faktury.example.com" in found[0].message
    ok = strip_links(cv, settings)
    assert ok.projects[1].link is None
    ok.projects[1] = ok.projects[1].model_copy(update={"points": ok.projects[1].points[:1] * 2})
    assert [v for v in validate(ok, profile, settings) if v.rule == "links"] == []


def test_validate_text_flags_links(profile, settings):
    found = validate_text("Strona: vh00001.vh.net.pl", profile, settings)
    assert [v.rule for v in found] == ["links"]


def test_settings_change_domains(profile, settings):
    custom = settings.model_copy(update={"cv_link_allowed_domains": ["github.com"]})
    assert not is_allowed_project_link("gitlab.com/example/x", custom)
