"""Domain models returned by the public ``Kap`` facade.

All models are **frozen** Pydantic models so they can safely be cached,
hashed, and compared by value.  They are intentionally decoupled from the
wire-format DTOs in ``_endpoints.py`` via ``from_row`` class-methods.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel

from ._endpoints import (
    BASE_URL,
    CompanyRow,
    DisclosureRow,
    ExpectedDisclosureRow,
    FundGroup,
    FundRow,
    LiveDisclosureRow,
)

if TYPE_CHECKING:
    pass

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y",
    "%Y-%m-%d",
)


def _parse_datetime(value: str) -> datetime:
    """Try multiple date-time formats and return the first that succeeds."""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise ValueError(f"Cannot parse datetime string: {value!r}")


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class Company(BaseModel, frozen=True):
    """A KAP member company (listed entity or financial institution).

    Attributes
    ----------
    oid:
        KAP-internal hex OID, required for disclosure queries.
    name:
        Full official name (``memberTitle``).
    ticker:
        Primary stock code(s) as returned by KAP (may be empty string for
        non-listed entities such as portfolio management companies).
    """

    oid: str
    name: str
    ticker: str

    @classmethod
    def from_row(cls, row: CompanyRow) -> Company:
        return cls(
            oid=row.memberOid or "",
            name=row.memberTitle or "",
            ticker=row.stockCodes or "",
        )


class Fund(BaseModel, frozen=True):
    """A KAP-registered investment fund.

    Attributes
    ----------
    oid:
        KAP-internal hex OID, required for fund disclosure queries.
    code:
        Short fund code (e.g. ``"AFA"``).
    title:
        Full fund title.
    fund_type:
        Fund type string as returned by KAP (e.g. ``"Hisse Senedi Fonu"``).
    fund_group:
        :class:`FundGroup` enum value (``BYF``, ``YF``, …).
    is_active:
        ``True`` if the fund is currently active (not liquidated).
    permalink:
        The fund's KAP permalink slug.
    """

    oid: str
    code: str
    title: str
    fund_type: str
    fund_group: FundGroup
    is_active: bool
    permalink: str

    @classmethod
    def from_row(cls, row: FundRow, fund_group: FundGroup) -> Fund:
        return cls(
            oid=row.oid or "",
            code=row.fundCode or "",
            title=row.fundTitle or "",
            fund_type=row.fundType or "",
            fund_group=fund_group,
            is_active=row.isActive if row.isActive is not None else True,
            permalink=row.fundPermaLink or "",
        )


class Disclosure(BaseModel, frozen=True):
    """A single KAP public disclosure (bildirim).

    Attributes
    ----------
    index:
        KAP disclosure index (numeric identifier).
    publish_datetime:
        Publication date/time (UTC+3, no timezone info stored).
    company_name:
        Full name of the disclosing entity.
    fund_code:
        Short fund code (e.g. ``"THF"``); empty string for company disclosures.
    stock_codes:
        Comma-separated list of associated stock codes (may be empty).
    subject:
        Disclosure subject / category.
    summary:
        Short summary / teaser text returned by KAP; may be empty.
    disclosure_type:
        Type code returned by KAP (``"FS"``, ``"DG"``, ``"FR"``, …).
    disclosure_class:
        Disclosure class code returned by KAP (``"ODA"``, ``"FR"``, ``"DG"``, ``"DUY"``, ``"DKB"``).
    has_attachment:
        Whether the disclosure has file attachments.
    is_late:
        Whether the disclosure was filed late.
    is_corrective:
        Whether this is a corrective disclosure.
    is_english:
        Whether the disclosure text is in English.
    url:
        Full URL to the disclosure detail page.
    """

    index: int
    publish_datetime: datetime
    company_name: str
    fund_code: str
    stock_codes: str
    subject: str
    summary: str
    disclosure_type: str
    disclosure_class: str = ""
    has_attachment: bool
    is_late: bool
    is_corrective: bool
    is_english: bool
    url: str

    @classmethod
    def from_row(cls, row: DisclosureRow) -> Disclosure:
        raw_date = row.publishDate or ""
        try:
            pub_dt = _parse_datetime(raw_date)
        except ValueError:
            pub_dt = datetime.min

        # New API uses kapTitle for funds, memberTitle for companies
        name = row.kapTitle or row.memberTitle or ""
        # has_attachment: new API uses attachmentCount, old uses hasAttachment
        has_att = (
            row.hasAttachment if row.hasAttachment is not None else (row.attachmentCount or 0) > 0
        )

        return cls(
            index=row.disclosureIndex,
            publish_datetime=pub_dt,
            company_name=name,
            fund_code=row.fundCode or "",
            stock_codes=row.stockCodes or "",
            subject=row.subject or "",
            summary=(row.summary or "").strip(),
            disclosure_type=row.disclosureType or "",
            disclosure_class=row.disclosureClass or "",
            has_attachment=has_att,
            is_late=row.isLate if row.isLate is not None else False,
            is_corrective=row.isCorrective if row.isCorrective is not None else False,
            is_english=row.isEnglish if row.isEnglish is not None else False,
            url=f"{BASE_URL}/tr/Bildirim/{row.disclosureIndex}",
        )


class Attachment(BaseModel, frozen=True):
    """A file attachment belonging to a KAP disclosure.

    Attributes
    ----------
    filename:
        Human-readable file name as shown on the KAP page (may be empty).
    url:
        Full absolute URL to download the attachment.
    """

    filename: str
    url: str


class FundDocument(BaseModel, frozen=True):
    """A pinned official document from a fund's KAP summary page."""

    doc_type: str
    file_oid: str
    disclosure_index: int | None = None
    filename: str = ""
    extension: str = ""
    url: str = ""


class FundSummary(BaseModel, frozen=True):
    """Structured metadata and official document links from ``/fon-bilgileri/ozet/``."""

    oid: str
    fund_code: str
    fund_name: str
    fund_type: str
    founder_title: str
    founder_oid: str
    is_active: bool
    permalink: str
    documents: dict[str, list[FundDocument]]

    def latest_document(self, doc_type: str) -> FundDocument | None:
        """Return the first (latest) document for *doc_type* (case-insensitive)."""
        needle = doc_type.strip().upper()
        for key, docs in self.documents.items():
            if key.upper() == needle and docs:
                return docs[0]
        return None


class ExpectedDisclosure(BaseModel, frozen=True):
    """A scheduled upcoming disclosure from KAP expected-disclosure inquiry endpoints."""

    start_date: str
    end_date: str
    subject: str
    year: int | None
    rule_type: str
    fund_code: str
    fund_name: str
    company_title: str
    stock_code: str

    @classmethod
    def from_row(cls, row: ExpectedDisclosureRow) -> ExpectedDisclosure:
        return cls(
            start_date=row.startDate or "",
            end_date=row.endDate or "",
            subject=row.subject or "",
            year=row.year,
            rule_type=row.ruleType or "",
            fund_code=row.fundCode or "",
            fund_name=row.fundName or "",
            company_title=row.companyTitle or "",
            stock_code=row.stockCode or "",
        )


class LiveDisclosure(BaseModel, frozen=True):
    """A lightweight disclosure item from KAP's live feed endpoint."""

    index: int
    publish_datetime: datetime
    title: str
    subject: str
    summary: str
    url: str

    @classmethod
    def from_row(cls, row: LiveDisclosureRow) -> LiveDisclosure:
        try:
            pub_dt = _parse_datetime(row.publishDate)
        except ValueError:
            pub_dt = datetime.min
        return cls(
            index=row.disclosureIndex,
            publish_datetime=pub_dt,
            title=(row.title or "").strip(),
            subject=(row.subject or "").strip(),
            summary=(row.summary or "").strip(),
            url=f"{BASE_URL}/tr/Bildirim/{row.disclosureIndex}",
        )
