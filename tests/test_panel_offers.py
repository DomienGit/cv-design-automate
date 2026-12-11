"""Panel: przycisk „Pobierz oferty”, lista ofert, przywracanie i usuwanie ofert."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session
from test_gmail import FakeService, raw_mail

from cv_app import gmail, offer_page
from cv_app.app import create_app
from cv_app.jobs import Job, JobBusy, JobRunner
from cv_app.models import Offer, OfferStatus
from cv_app.pipeline import PipelineError

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def panel(settings, monkeypatch):
    settings.offer_fetch_delay = 0
    monkeypatch.setattr(gmail, "load_credentials", lambda s, interactive: object())
    monkeypatch.setattr(gmail, "build_service", lambda creds: FakeService({"m1": raw_mail(24)}))
    page = (FIXTURES / "offers" / "pracuj_offer.html").read_text(encoding="utf-8")
    fetched: list[str] = []

    def fake_fetch(url, s):
        fetched.append(url)
        return page

    monkeypatch.setattr(offer_page, "http_fetch", fake_fetch)
    with TestClient(create_app(settings, jobs=JobRunner(background=False))) as c:
        c.fetched = fetched
        yield c


def test_fetch_button_enabled(panel):
    html = panel.get("/").text
    assert 'id="fetch-offers"' in html
    assert "disabled" not in html.split('id="fetch-offers"')[1].split(">")[0]


def test_fetch_offers_job_lists_offers(panel):
    job = panel.post("/api/offers/fetch").json()
    assert job["status"] == "done", job
    assert any("Maile: 1" in line for line in job["log"])

    data = panel.get("/api/offers").json()
    total = job["result"]["added"] + job["result"]["rejected"]
    assert total == 3
    assert len(data["offers"]) == job["result"]["added"] > 0
    assert len(panel.fetched) == job["result"]["added"]
    assert data["offers"][0]["fetched_at"] is not None

    html = panel.get("/").text
    for offer in data["offers"]:
        assert offer["title"] in html
    assert "Aplikuję" in html
    assert "Zmień CV" not in html  # przycisk usunięty
    assert "gotowe" in html  # ostatnie zadanie widać po odświeżeniu

    again = panel.post("/api/offers/fetch").json()
    assert again["result"] == {"added": 0, "rejected": 0}  # deduplikacja


def test_fetch_offers_gmail_error(panel, monkeypatch):
    def no_login(s, interactive):
        raise gmail.GmailError("Brak pliku credentials.json")

    monkeypatch.setattr(gmail, "load_credentials", no_login)
    job = panel.post("/api/offers/fetch").json()
    assert job["status"] == "error"
    assert "credentials.json" in job["error"]
    assert "błąd" in panel.get("/").text


def _add_offer(client, **fields) -> int:
    with Session(client.app.state.engine) as session:
        offer = Offer(source="pracuj", external_id="9", title="Junior DevOps", **fields)
        session.add(offer)
        session.commit()
        return offer.id


def test_restore_rejected_offer(panel):
    offer_id = _add_offer(
        panel, url="https://www.pracuj.pl/praca/x,oferta,9", status=OfferStatus.REJECTED
    )
    html = panel.get("/").text
    assert "Odrzucone przez filtr (1)" in html

    job = panel.post(f"/api/offers/{offer_id}/restore").json()
    assert job["status"] == "done", job
    data = panel.get("/api/offers").json()
    assert [o["id"] for o in data["offers"]] == [offer_id]
    assert data["rejected"] == []
    assert panel.fetched == ["https://www.pracuj.pl/praca/x,oferta,9"]


def test_only_one_job_at_a_time(panel):
    runner: JobRunner = panel.app.state.jobs
    runner.current = Job(id=99, kind="fetch", label="Pobieranie ofert z Gmaila")
    r = panel.post("/api/offers/fetch")
    assert r.status_code == 409
    assert "Trwa już" in r.json()["detail"]
    assert panel.get("/api/jobs/current").json()["id"] == 99


def test_job_runner_records_errors():
    runner = JobRunner(background=False)

    def fail(log):
        log("krok 1")
        raise PipelineError("Gmail: brak sieci")

    job = runner.start("fetch", "x", fail)
    assert job.status == "error" and job.error == "Gmail: brak sieci"
    assert job.log == ["krok 1"]
    assert runner.get(job.id) is job

    boom = runner.start("fetch", "y", lambda log: 1 / 0)
    assert boom.status == "error" and "Nieoczekiwany" in boom.error


def test_job_runner_background_thread():
    import threading

    gate = threading.Event()
    runner = JobRunner()
    job = runner.start("fetch", "x", lambda log: gate.wait(5) and {"ok": True})
    with pytest.raises(JobBusy):
        runner.start("fetch", "y", lambda log: None)
    gate.set()
    for _ in range(100):
        if job.status != "running":
            break
        threading.Event().wait(0.01)
    assert job.status == "done" and job.result == {"ok": True}


def test_offer_shows_source_portal(panel):
    with Session(panel.app.state.engine) as session:
        session.add(Offer(source="nofluff", external_id="junior-devops-x", title="Junior DevOps"))
        session.commit()
    data = panel.get("/api/offers").json()
    assert data["offers"][0]["source_label"] == "No Fluff Jobs"
    assert "No Fluff Jobs" in panel.get("/").text


def test_delete_offer_hides_it(panel):
    offer_id = _add_offer(panel)
    assert 'data-action="delete"' in panel.get("/").text

    r = panel.post(f"/api/offers/{offer_id}/delete")
    assert r.status_code == 200 and r.json() == {"deleted": offer_id}
    assert panel.get("/api/offers").json() == {"offers": [], "rejected": []}
    with Session(panel.app.state.engine) as session:
        assert session.get(Offer, offer_id).status == OfferStatus.HIDDEN  # dedup pamięta


def test_mark_offer_read_and_unread(panel):
    offer_id = _add_offer(panel, url="https://www.pracuj.pl/praca/x,oferta,9")
    html = panel.get("/").text
    assert 'data-read="no"' in html and "Oznacz jako przeczytaną" in html
    assert "tylko nieprzeczytane" in html and "data-offer-link" in html
    assert panel.get("/api/offers").json()["offers"][0]["read"] is False

    r = panel.post(f"/api/offers/{offer_id}/read", json={"read": True})
    assert r.status_code == 200 and r.json() == {"id": offer_id, "read": True}
    with Session(panel.app.state.engine) as session:
        first = session.get(Offer, offer_id).read_at
    assert first is not None
    panel.post(f"/api/offers/{offer_id}/read", json={"read": True})  # drugi raz bez zmian
    with Session(panel.app.state.engine) as session:
        assert session.get(Offer, offer_id).read_at == first
    html = panel.get("/").text
    assert 'data-read="yes"' in html and "Oznacz jako nieprzeczytaną" in html
    assert "przeczytana</span>" in html

    r = panel.post(f"/api/offers/{offer_id}/read", json={"read": False})
    assert r.json() == {"id": offer_id, "read": False}
    offer = panel.get("/api/offers").json()["offers"][0]
    assert offer["read"] is False and offer["read_at"] is None
    assert offer["status"] == "new"  # stan „przeczytana” nie rusza statusu oferty
    assert panel.post("/api/offers/999/read", json={"read": True}).status_code == 404


def test_read_does_not_change_applied(panel):
    offer_id = _add_offer(panel, status=OfferStatus.APPLIED)
    panel.post(f"/api/offers/{offer_id}/read", json={"read": True})
    panel.post(f"/api/offers/{offer_id}/read", json={"read": False})
    offer = panel.get("/api/offers").json()["offers"][0]
    assert offer["applied"] and offer["status"] == "applied"


def _section(html: str, tab: str) -> str:
    return html.split(f'id="tab-{tab}"')[1].split("</section>")[0]


def test_applied_offer_moves_to_applied_tab(panel):
    offer_id = _add_offer(panel, url="https://www.pracuj.pl/praca/x,oferta,9")
    html = panel.get("/").text
    assert 'data-tab="applied"' in html and "Zaaplikowane" in html
    assert f'data-offer-id="{offer_id}"' in _section(html, "offers")
    assert f'data-offer-id="{offer_id}"' not in _section(html, "applied")

    panel.post(f"/api/offers/{offer_id}/applied", json={"applied": True})
    html = panel.get("/").text
    assert f'data-offer-id="{offer_id}"' not in _section(html, "offers")
    applied = _section(html, "applied")
    assert f'data-offer-id="{offer_id}"' in applied and "Cofnij „aplikuję”" in applied
    assert "tylko aplikuję" not in html

    panel.post(f"/api/offers/{offer_id}/applied", json={"applied": False})
    html = panel.get("/").text
    assert f'data-offer-id="{offer_id}"' in _section(html, "offers")
    assert f'data-offer-id="{offer_id}"' not in _section(html, "applied")


def test_deleted_offer_does_not_come_back_on_fetch(panel):
    panel.post("/api/offers/fetch")
    data = panel.get("/api/offers").json()
    ids = [o["id"] for o in data["offers"] + data["rejected"]]
    for offer_id in ids:
        assert panel.post(f"/api/offers/{offer_id}/delete").status_code == 200

    again = panel.post("/api/offers/fetch").json()
    assert again["result"] == {"added": 0, "rejected": 0}
    assert panel.get("/api/offers").json() == {"offers": [], "rejected": []}


def test_delete_rejected_offer_and_errors(panel):
    offer_id = _add_offer(panel, status=OfferStatus.REJECTED)
    assert panel.post("/api/offers/999/delete").status_code == 404

    runner: JobRunner = panel.app.state.jobs
    runner.current = Job(id=99, kind="fetch", label="Pobieranie ofert z Gmaila")
    assert panel.post(f"/api/offers/{offer_id}/delete").status_code == 409
    runner.current = None

    assert panel.post(f"/api/offers/{offer_id}/delete").status_code == 200
    assert panel.get("/api/offers").json()["rejected"] == []


def test_offer_list_shows_work_modes_and_filter(settings):
    from cv_app.db import init_db, make_engine

    engine = make_engine(settings)
    init_db(engine)
    with Session(engine) as session:
        session.add_all(
            [
                Offer(source="pracuj", external_id="1", title="Admin", work_modes=["office"]),
                Offer(
                    source="justjoin",
                    external_id="2",
                    title="DevOps",
                    work_modes=["hybrid", "remote"],
                ),
                Offer(source="nofluff", external_id="3", title="Bez trybu"),
            ]
        )
        session.commit()
    with TestClient(create_app(settings)) as c:
        offers = {o["title"]: o for o in c.get("/api/offers").json()["offers"]}
        html = c.get("/").text
    assert offers["DevOps"]["work_mode_labels"] == ["hybrydowy", "zdalny"]
    assert offers["Bez trybu"]["work_modes"] == []
    assert 'data-work-modes="hybrid remote"' in html
    assert '<span class="tag mode-tag" title="Tryb pracy">stacjonarny</span>' in html
    for code in ("office", "hybrid", "remote"):
        assert f'name="work-mode" value="{code}"' in html
    filter_html = html.split('class="work-mode-filter"')[1].split("</div>")[0]
    assert 'stacjonarny\n          <span class="muted">(1)</span>' in filter_html
    assert 'zdalny\n          <span class="muted">(1)</span>' in filter_html
