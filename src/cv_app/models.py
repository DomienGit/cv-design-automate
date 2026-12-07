"""Modele bazy danych: oferta pracy i wygenerowane CV."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Optional

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


def _now() -> datetime:
    return datetime.now(UTC)


class OfferStatus(StrEnum):
    NEW = "new"  # nowa, czeka na decyzję
    REJECTED = "rejected"  # odrzucona przez filtr trafności
    SELECTED = "selected"  # zaznaczona (nieużywane)
    HIDDEN = "hidden"  # ukryta przez użytkownika
    APPLIED = "applied"  # aplikuję / aplikowałem (przycisk w panelu)


class CVStatus(StrEnum):
    QUEUED = "queued"
    GENERATING = "generating"
    DRAFT = "draft"
    READY = "ready"
    SENT = "sent"
    ERROR = "error"


class Offer(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)

    # Klucz deduplikacji: źródło + numer oferty (np. "pracuj", "1005236889").
    source: str = Field(index=True)
    external_id: str = Field(index=True)

    # Pola pokazywane w panelu.
    title: str
    locations: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    requirements: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    responsibilities: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )

    technologies: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, server_default="[]")
    )

    # Tryb pracy: kody "office" / "hybrid" / "remote" (cv_app.work_mode), może być kilka.
    work_modes: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, server_default="[]")
    )

    # Pola techniczne.
    company: str | None = None
    salary: str | None = None
    language: str | None = None  # "pl" / "en"
    url: str | None = None
    mail_message_id: str | None = Field(default=None, index=True)
    mail_date: datetime | None = None
    category: str | None = None  # np. "devops", "helpdesk"
    incomplete: bool = False  # strona się nie pobrała albo nie ma na niej wymagań
    # Niepełna oferta: oczyszczona treść strony (``offer_page.page_digest``) do skopiowania.
    description: str | None = None
    fetched_at: datetime | None = None  # kiedy pobrano i odczytano stronę oferty
    filter_reason: str | None = None  # dlaczego filtr przyjął albo odrzucił ofertę
    status: OfferStatus = Field(default=OfferStatus.NEW, index=True)
    # Kiedy Dominik oznaczył ofertę jako przeczytaną (przycisk albo kliknięcie w link);
    # None = nieprzeczytana. Niezależne od statusu, więc „aplikuję” zostaje bez zmian.
    read_at: datetime | None = None
    created_at: datetime = Field(default_factory=_now)

    # CV z biblioteki przypisane do oferty: klucz (np. "DevOps/cv-aws") i wynik
    # dopasowania. Skrypt wybiera najlepsze; ``cv_manual`` = Dominik zmienił je sam
    # w panelu i ponowny dobór już go nie nadpisuje.
    cv_key: str | None = None
    cv_score: int | None = None
    cv_manual: bool = Field(default=False, sa_column_kwargs={"server_default": "0"})

    cvs: list["CV"] = Relationship(back_populates="offer")

    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_offer_source_id"),)


class CV(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    offer_id: int | None = Field(default=None, foreign_key="offer.id", index=True)

    language: str = "pl"
    status: CVStatus = Field(default=CVStatus.QUEUED, index=True)
    blocks: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    variant: str | None = None  # wariant bazowy, z którego powstało CV
    profile_version: str | None = None
    template_version: str | None = None
    pdf_path: str | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    offer: Optional["Offer"] = Relationship(back_populates="cvs")


class SyncState(SQLModel, table=True):
    """Stan synchronizacji źródła (np. "gmail"): czas ostatniego udanego pobrania."""

    key: str = Field(primary_key=True)
    last_sync_at: datetime
