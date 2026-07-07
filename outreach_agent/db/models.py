"""SQLAlchemy ORM models."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now() -> datetime:
    return datetime.utcnow()


class Base(DeclarativeBase):
    pass


# --- Discovery / Companies --------------------------------------------------


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    name: Mapped[str] = mapped_column(String(255))
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    website_url: Mapped[str | None] = mapped_column(String(512))

    naics: Mapped[str | None] = mapped_column(String(16), index=True)
    naics_text: Mapped[str | None] = mapped_column(String(255))

    address_line1: Mapped[str | None] = mapped_column(String(255))
    address_line2: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(128), index=True)
    state: Mapped[str | None] = mapped_column(String(64), index=True)
    postcode: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str | None] = mapped_column(String(64), default="US")
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)

    phone_main: Mapped[str | None] = mapped_column(String(32))
    employee_estimate: Mapped[int | None] = mapped_column(Integer)
    multi_site: Mapped[bool | None] = mapped_column(Boolean)

    status: Mapped[str] = mapped_column(
        String(32), default="discovered", index=True,
        doc="discovered | enriched | verified | rejected | harvested",
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    # Relationships
    discoveries: Mapped[list["Discovery"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    enrichments: Mapped[list["Enrichment"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    verifications: Mapped[list["Verification"]] = relationship(
        back_populates="company",
        cascade="all, delete-orphan",
        primaryjoin="and_(Verification.target_kind=='company', "
                    "foreign(Verification.target_id)==Company.id)",
        viewonly=True,
    )
    contacts: Mapped[list["Contact"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    icp_scores: Mapped[list["IcpScore"]] = relationship(back_populates="company", cascade="all, delete-orphan")


class Discovery(Base):
    __tablename__ = "discoveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(64), index=True)
    source_record_id: Mapped[str] = mapped_column(String(255))
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    company: Mapped["Company"] = relationship(back_populates="discoveries")

    __table_args__ = (
        UniqueConstraint("source", "source_record_id", name="uq_discovery_source_rec"),
    )


class Enrichment(Base):
    __tablename__ = "enrichments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(64), index=True)  # whois|dns|dmarc|website|tech|ssl|subdomains|wayback|breaches
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    ttl_hours: Mapped[int | None] = mapped_column(Integer, default=24 * 7)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)

    company: Mapped["Company"] = relationship(back_populates="enrichments")


class Verification(Base):
    __tablename__ = "verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_kind: Mapped[str] = mapped_column(String(16), index=True)  # 'company' or 'contact'
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    stage: Mapped[str] = mapped_column(String(16), index=True)  # domain|business|web|person|contact
    passed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)  # 0..100
    checks: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    reasons: Mapped[list[str] | None] = mapped_column(JSON)
    verified_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    # Polymorphic-style back-relations are handled via Company.verifications viewonly
    company: Mapped["Company | None"] = relationship(
        primaryjoin="and_(Verification.target_kind=='company', "
                    "foreign(Verification.target_id)==Company.id)",
        viewonly=True,
        overlaps="verifications",
    )

    __table_args__ = (
        Index("ix_verif_target", "target_kind", "target_id", "stage"),
    )


# --- Contacts ---------------------------------------------------------------


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)

    first_name: Mapped[str | None] = mapped_column(String(128))
    last_name: Mapped[str | None] = mapped_column(String(128))
    full_name: Mapped[str | None] = mapped_column(String(255), index=True)
    title: Mapped[str | None] = mapped_column(String(255))

    email: Mapped[str | None] = mapped_column(String(255), index=True)
    email_pattern: Mapped[str | None] = mapped_column(String(64))
    email_status: Mapped[str] = mapped_column(String(32), default="unknown")  # unknown|format_ok|mx_ok|smtp_ok|invalid
    email_is_catchall: Mapped[bool | None] = mapped_column(Boolean)
    email_is_role: Mapped[bool | None] = mapped_column(Boolean)

    phone_e164: Mapped[str | None] = mapped_column(String(32), index=True)
    phone_carrier: Mapped[str | None] = mapped_column(String(64))
    phone_line_type: Mapped[str | None] = mapped_column(String(32))

    linkedin_url: Mapped[str | None] = mapped_column(String(512))

    source: Mapped[str | None] = mapped_column(String(64))
    source_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    confidence_score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    company: Mapped["Company"] = relationship(back_populates="contacts")


# --- ICP scoring ------------------------------------------------------------


class IcpScore(Base):
    __tablename__ = "icp_scores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    score: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reasons: Mapped[list[str] | None] = mapped_column(JSON)
    rule_version: Mapped[str] = mapped_column(String(16), default="v1")
    scored_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    company: Mapped["Company"] = relationship(back_populates="icp_scores")


# --- Sources / Agent --------------------------------------------------------


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(64))  # discover | enrich
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    total_pulled: Mapped[int] = mapped_column(Integer, default=0)
    total_verified_yield: Mapped[int] = mapped_column(Integer, default=0)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    tick_no: Mapped[int | None] = mapped_column(Integer)
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    decisions: Mapped[list[str] | None] = mapped_column(JSON)
    cost_usd_anthropic: Mapped[float] = mapped_column(Float, default=0.0)
    cost_usd_other: Mapped[float] = mapped_column(Float, default=0.0)
    produced_companies: Mapped[int] = mapped_column(Integer, default=0)
    produced_verified_contacts: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text)


class DedupKey(Base):
    __tablename__ = "dedup_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # domain | email | phone
    key_norm: Mapped[str] = mapped_column(String(255), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (
        UniqueConstraint("kind", "key_norm", name="uq_dedup_kind_key"),
    )


class HttpLog(Base):
    __tablename__ = "http_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    host: Mapped[str] = mapped_column(String(255), index=True)
    method: Mapped[str] = mapped_column(String(8))
    url: Mapped[str] = mapped_column(String(1024))
    status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
