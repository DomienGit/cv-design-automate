"""Tryb pracy: rozpoznawanie w tekście i odczyt ze stron ofert czterech portali.

Fragmenty HTML są krótkie i zmyślone, ale mają ten sam układ co prawdziwe strony
(sprawdzony na zapisanych stronach ofert z Pracuj.pl, JustJoin.it, No Fluff Jobs
i theprotocol.it).
"""

from __future__ import annotations

import json

import pytest
from sqlmodel import Session

from cv_app.db import init_db, make_engine
from cv_app.models import Offer
from cv_app.offer_page import OfferDetails, PageCache, apply_details, extract_from_html
from cv_app.pipeline import backfill_work_modes
from cv_app.work_mode import modes_from_text, work_mode_labels


@pytest.mark.parametrize(
    ("text", "modes"),
    [
        ("praca stacjonarna", ["office"]),
        ("Office", ["office"]),
        ("on-site", ["office"]),
        ("praca hybrydowa", ["hybrid"]),
        ("Hybrid", ["hybrid"]),
        ("praca zdalna", ["remote"]),
        ("Zdalnie", ["remote"]),
        ("Remote", ["remote"]),
        ("home office work", ["remote"]),  # nie „office”
        ("praca stacjonarna, praca hybrydowa, praca zdalna", ["office", "hybrid", "remote"]),
        ("Permanent", []),
        ("", []),
    ],
)
def test_modes_from_text(text, modes):
    assert modes_from_text(text) == modes


def test_labels_in_fixed_order():
    assert work_mode_labels(["remote", "office", "remote"]) == ["stacjonarny", "zdalny"]


PRACUJ = """<html><body><h1 data-test="text-positionName">Junior IT</h1>
<ul data-test="sections-benefit-list">
<li data-test="sections-benefit-work-modes-hybrid"><div>praca hybrydowa</div></li>
</ul>
<script>window.__STATE__={"workModes":[{"code":"hybrid","name":"praca hybrydowa"}]}</script>
</body></html>"""

PRACUJ_MANY = """<html><body><ul>
<li data-test="sections-benefit-work-modes-many"><div>praca stacjonarna, praca hybrydowa</div></li>
</ul></body></html>"""

PRACUJ_JSON_ONLY = (
    '<html><body><script>{"workModes":[{"description":"","code":"full-office"},'
    '{"code":"home-office"}]}</script></body></html>'
)

JUSTJOIN = (
    '<html><body><h1>Junior Admin</h1><script>self.__next_f.push([1,"{'
    '\\"workplaceType\\":{\\"label\\":\\"office\\",\\"value\\":\\"office\\"},'
    '\\"similar\\":[{\\"workplaceType\\":\\"remote\\"}]}"])</script></body></html>'
)


def nofluff(location: dict, pin: str = "Hybrydowo +1") -> str:
    state = {
        "USER_COUNTRY": {"isoCode": "PL"},
        "/posting/junior-python-firma-lodz?region=pl": {"title": "Junior", "location": location},
        "/joboffers/X/similar": {"items": [{"location": {"fullyRemote": True}}]},
    }
    return (
        f'<html><body><span data-cy="location_pin">{pin}</span>'
        f'<script id="serverApp-state" type="application/json">{json.dumps(state)}</script>'
        "</body></html>"
    )


THEPROTOCOL = """<html><body><div data-test="section-workModes">
<span data-test="text-workModes">tryb pracy:</span>
<span data-test="content-workModes">hybrydowa, zdalna</span> więcej</div></body></html>"""

JSON_LD = """<html><body><script type="application/ld+json">
{"@type": "JobPosting", "title": "Admin", "jobLocationType": "TELECOMMUTE"}
</script></body></html>"""


@pytest.mark.parametrize(
    ("html", "modes"),
    [
        (PRACUJ, ["hybrid"]),
        (PRACUJ_MANY, ["office", "hybrid"]),
        (PRACUJ_JSON_ONLY, ["office", "remote"]),
        (JUSTJOIN, ["office"]),  # nie „remote” z podobnych ofert
        (nofluff({"remote": 2, "remoteFlexible": False, "hybridDesc": ""}), ["hybrid"]),
        (nofluff({"remote": 0, "remoteFlexible": True, "hybridDesc": ""}), ["hybrid"]),
        (nofluff({"remote": 5, "remoteFlexible": False}, "100% współpraca zdalna"), ["remote"]),
        (nofluff({"remote": 0, "remoteFlexible": False, "hybridDesc": ""}, "Warszawa"), ["office"]),
        (THEPROTOCOL, ["hybrid", "remote"]),
        (JSON_LD, ["remote"]),
        ("<html><body><h1>Oferta</h1></body></html>", []),
    ],
)
def test_extract_from_html_reads_work_modes(html, modes):
    assert extract_from_html(html).work_modes == modes


def test_apply_details_keeps_mail_modes_when_page_has_none():
    offer = Offer(source="justjoin", external_id="x", title="T", work_modes=["hybrid"])
    apply_details(offer, OfferDetails())
    assert offer.work_modes == ["hybrid"]
    apply_details(offer, OfferDetails(work_modes=["remote", "office"]))
    assert offer.work_modes == ["office", "remote"]


def test_backfill_from_cached_pages(settings):
    engine = make_engine(settings)
    init_db(engine)
    cache = PageCache(settings)
    cache.put("theprotocol", "uuid-1", THEPROTOCOL)
    with Session(engine) as session:
        old = Offer(source="theprotocol", external_id="uuid-1", title="Help desk")
        known = Offer(source="pracuj", external_id="1", title="Admin", work_modes=["office"])
        no_page = Offer(source="pracuj", external_id="2", title="Bez strony")
        session.add_all([old, known, no_page])
        session.commit()
        logs: list[str] = []
        assert backfill_work_modes(settings, session, logs.append) == 1
        session.refresh(old)
        session.refresh(no_page)
        assert old.work_modes == ["hybrid", "remote"]
        assert no_page.work_modes == []
        assert logs


def test_panel_start_backfills_work_modes(settings):
    import time

    from fastapi.testclient import TestClient

    from cv_app.app import create_app

    engine = make_engine(settings)
    init_db(engine)
    PageCache(settings).put("theprotocol", "uuid-1", THEPROTOCOL)
    with Session(engine) as session:
        session.add(Offer(source="theprotocol", external_id="uuid-1", title="Help desk"))
        session.commit()
    settings.backfill_on_start = True
    with TestClient(create_app(settings)) as c:
        for _ in range(50):
            offers = c.get("/api/offers").json()["offers"]
            if offers[0]["work_modes"]:
                break
            time.sleep(0.05)
    assert offers[0]["work_modes"] == ["hybrid", "remote"]
