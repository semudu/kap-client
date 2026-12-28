"""High-level KAP API facade.

Usage::

    from kap_client import Kap, DisclosureClass

    with Kap() as kap:
        disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-12-31")
        latest_oda = kap.fetch_disclosures(
            None, "2024-03-01", "2024-03-05", disclosure_class=DisclosureClass.ODA
        )
        funds = kap.fetch_funds("YF")
        attachments = kap.fetch_attachments(disclosures[0].index)
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from ._client import KapHttpClient
from ._endpoints import (
    BASE_URL,
    COMPANY_ITEMS_URL,
    DISCLOSURE_DETAIL_URL,
    FILE_DOWNLOAD_URL,
    FUND_DISCLOSURE_FILTER_URL,
    FUND_DISCLOSURE_QUERY_URL,
    FUND_LIST_URL,
    FUND_MEMBERS_URL,
    MEMBER_DISCLOSURE_QUERY_URL,
    NOTIFICATION_ATTACHMENT_URL,
    CompanyRow,
    DisclosureClass,
    DisclosureRow,
    FilterDisclosureBasic,
    FundDisclosureQueryBody,
    FundGroup,
    FundRow,
    MemberDisclosureQueryBody,
)
from ._models import Attachment, Company, Disclosure, Fund
from .exceptions import CompanyNotFoundError

logger = logging.getLogger(__name__)

DateLike = str | date | datetime
_FUND_MAX_CHUNK_DAYS = 90


def _date_str(d: DateLike) -> str:
    """Normalise any date-like value to ``'YYYY-MM-DD'``."""
    if isinstance(d, str):
        return d
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    return d.strftime("%Y-%m-%d")


def _parse_date(d: DateLike) -> date:
    """Normalise any date-like value to a ``datetime.date``."""
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return date.fromisoformat(d.strip()[:10])


def _iter_year_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """Split ``[start, end]`` along calendar-year boundaries (inclusive)."""
    if start > end:
        raise ValueError("start_date must be <= end_date")
    chunks: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        year_end = date(cur.year, 12, 31)
        chunk_end = min(year_end, end)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _iter_fund_chunks(
    start: date,
    end: date,
    max_days: int = _FUND_MAX_CHUNK_DAYS,
) -> list[tuple[date, date]]:
    """Split ``[start, end]`` by calendar-year boundaries and *max_days* windows."""
    if start > end:
        raise ValueError("start_date must be <= end_date")
    if max_days < 1:
        raise ValueError("max_days must be at least 1")
    chunks: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        year_end = date(cur.year, 12, 31)
        window_end = cur + timedelta(days=max_days - 1)
        chunk_end = min(year_end, end, window_end)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _dedupe_and_sort(disclosures: list[Disclosure]) -> list[Disclosure]:
    """Deduplicate disclosures by ``index`` and sort newest first."""
    seen: set[int] = set()
    unique: list[Disclosure] = []
    for disc in disclosures:
        if disc.index not in seen:
            seen.add(disc.index)
            unique.append(disc)
    return sorted(unique, key=lambda d: d.publish_datetime, reverse=True)


def _normalize_disclosure_class(value: DisclosureClass | str | None) -> str:
    """Normalise a ``DisclosureClass`` enum or string value to its wire code."""
    if value is None:
        return ""
    if isinstance(value, DisclosureClass):
        return value.value
    cleaned = value.strip().upper()
    if not cleaned:
        return ""
    try:
        return DisclosureClass(cleaned).value
    except ValueError:
        return cleaned


class Kap:
    """Facade for the KAP (Kamuyu Aydınlatma Platformu) API.

    Provides friendly methods for fetching company and fund disclosures,
    company and fund lists, disclosure detail pages, and file attachments.
    All network I/O happens inside the context manager block.

    Caches
    ------
    Company list and fund lists are cached per instance (thread-safe via
    ``RLock``) to avoid redundant network requests.  Pass ``refresh=True`` to
    any cached method to force a fresh fetch.

    Parameters
    ----------
    timeout:
        Per-request timeout in seconds (default: ``30.0``).
    max_retries:
        Maximum number of attempts per HTTP request (default: ``3``).
    sleep_on_rate_limit:
        If ``True`` (default), sleep and retry on HTTP 429 until
        *max_retries* is exhausted.  Set to ``False`` in daemons/schedulers
        that manage their own rate limiting.
    before_request:
        Optional callback invoked before each outgoing HTTP attempt.
    jitter:
        Optional ``(min_seconds, max_seconds)`` pre-request delay tuple.

    Examples
    --------
    ::

        with Kap() as kap:
            # Fetch all active YF funds
            funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)

            # Fetch THYAO disclosures for 2024
            disclosures = kap.fetch_disclosures(
                "THYAO", start_date="2024-01-01", end_date="2024-12-31"
            )

            # Download attachments from the first disclosure
            attachments = kap.fetch_attachments(disclosures[0].index)
            if attachments:
                data = kap.download_attachment(attachments[0])
    """

    def __init__(
        self,
        timeout: float = 30.0,
        *,
        max_retries: int = 3,
        sleep_on_rate_limit: bool = True,
        before_request: Callable[[], None] | None = None,
        jitter: tuple[float, float] | None = None,
    ) -> None:
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep_on_rate_limit = sleep_on_rate_limit
        self._before_request = before_request
        self._jitter = jitter
        self._http: KapHttpClient | None = None
        self._cache_lock = threading.RLock()

        # --- instance-level caches ---
        # ticker → Company  (populated by _load_companies)
        self._companies_cache: dict[str, Company] = {}
        # oid → Company (same objects, alternate index)
        self._companies_by_oid_cache: dict[str, Company] = {}
        # "{fund_group}-{active|all}" → [Fund]
        self._funds_cache: dict[str, list[Fund]] = {}
        # fund_group → [Company]  (portfolio management companies)
        self._fund_members_cache: dict[str, list[Company]] = {}

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> Kap:
        self._http = KapHttpClient(
            timeout=self._timeout,
            max_retries=self._max_retries,
            sleep_on_rate_limit=self._sleep_on_rate_limit,
            before_request=self._before_request,
            jitter=self._jitter,
        ).__enter__()
        return self

    def __exit__(self, *args: object) -> None:
        if self._http is not None:
            self._http.__exit__(*args)
            self._http = None

    # ------------------------------------------------------------------
    # Company / member methods
    # ------------------------------------------------------------------

    def fetch_companies(self, *, refresh: bool = False) -> list[Company]:
        """Return all KAP-registered companies (listed and non-listed).

        Results are cached for the lifetime of the context manager.

        Parameters
        ----------
        refresh:
            Force a fresh network request, bypassing the instance cache.
        """
        if not refresh:
            with self._cache_lock:
                if self._companies_cache:
                    return list(self._companies_cache.values())
        self._load_companies()
        with self._cache_lock:
            return list(self._companies_cache.values())

    def find_company(self, ticker: str, *, refresh: bool = False) -> Company:
        """Resolve a ticker symbol to a :class:`Company`.

        Parameters
        ----------
        ticker:
            Stock code as listed on BIST (case-insensitive).
        refresh:
            Force a fresh company list fetch.

        Raises
        ------
        CompanyNotFoundError:
            If the ticker cannot be found in the KAP member list.
        """
        ticker_upper = ticker.upper()
        if not refresh:
            with self._cache_lock:
                cached = self._companies_cache.get(ticker_upper)
                if cached is not None:
                    return cached
        self._load_companies()
        with self._cache_lock:
            found = self._companies_cache.get(ticker_upper)
        if found is None:
            raise CompanyNotFoundError(ticker)
        return found

    # ------------------------------------------------------------------
    # Fund methods
    # ------------------------------------------------------------------

    def fetch_funds(
        self,
        fund_group: FundGroup | str,
        *,
        include_liquidated: bool = False,
        refresh: bool = False,
    ) -> list[Fund]:
        """Return all funds for the given *fund_group*.

        Parameters
        ----------
        fund_group:
            :class:`FundGroup` enum or its string value (``"YF"``, ``"EYF"``, …).
        include_liquidated:
            If ``True``, also fetch liquidated funds (status ``T``) in addition
            to active funds (status ``Y``).  The combined list is returned.
        refresh:
            Force a fresh network request.
        """
        http = self._require_http()
        group = FundGroup(fund_group) if isinstance(fund_group, str) else fund_group
        cache_key = f"{group.value}-{'all' if include_liquidated else 'active'}"

        if not refresh:
            with self._cache_lock:
                cached = self._funds_cache.get(cache_key)
                if cached is not None:
                    return cached

        rows = http.get(f"{FUND_LIST_URL}/{group.value}/Y")
        funds = [Fund.from_row(FundRow.model_validate(r), group) for r in rows]

        if include_liquidated:
            liq_rows = http.get(f"{FUND_LIST_URL}/{group.value}/T")
            funds += [Fund.from_row(FundRow.model_validate(r), group) for r in liq_rows]

        with self._cache_lock:
            self._funds_cache[cache_key] = funds
        return funds

    def fetch_fund_members(
        self,
        fund_group: FundGroup | str,
        *,
        refresh: bool = False,
    ) -> list[Company]:
        """Return portfolio management companies for the given *fund_group*.

        Parameters
        ----------
        fund_group:
            :class:`FundGroup` enum or its string value.
        refresh:
            Force a fresh network request.
        """
        http = self._require_http()
        group = FundGroup(fund_group) if isinstance(fund_group, str) else fund_group
        cache_key = group.value

        if not refresh:
            with self._cache_lock:
                cached = self._fund_members_cache.get(cache_key)
                if cached is not None:
                    return cached

        rows = http.get(f"{FUND_MEMBERS_URL}/{group.value}")
        members = [Company.from_row(CompanyRow.model_validate(r)) for r in rows]
        with self._cache_lock:
            self._fund_members_cache[cache_key] = members
        return members

    def fetch_fund_general_info(self, permalink: str) -> dict[str, Any]:
        """Fetch general information of a fund from its KAP permalink page.

        Parameters
        ----------
        permalink:
            The fund's KAP permalink slug (e.g. ``"tly-tera-portfoy-birinci-serbest-fon"``).

        Returns
        -------
        dict[str, Any]:
            A dictionary containing parsed general information key-value pairs.
        """
        http = self._require_http()
        url = f"{BASE_URL}/tr/fon-bilgileri/genel/{permalink}"
        html = http.get_html(url)

        # Extract Next.js chunks from self.__next_f.push
        chunks = []
        matches = re.finditer(r'self\.__next_f\.push\(\[\d+,\s*"(.*?)"\]\)', html)
        for m in matches:
            escaped_chunk = m.group(1)
            try:
                chunk = json.loads(f'"{escaped_chunk}"')
                chunks.append(chunk)
            except Exception:
                pass

        full_payload = "".join(chunks)

        results: dict[str, Any] = {}

        # Parse all objects having "itemName", "itemKey", "value"
        idx = 0
        while True:
            idx = full_payload.find('"itemName":', idx)
            if idx == -1:
                break

            start_brace = full_payload.rfind("{", 0, idx)
            if start_brace != -1:
                brace_count = 0
                in_string = False
                escape = False
                end_idx = -1

                for i in range(start_brace, len(full_payload)):
                    char = full_payload[i]
                    if escape:
                        escape = False
                        continue
                    if char == "\\":
                        escape = True
                        continue
                    if char == '"':
                        in_string = not in_string
                        continue
                    if not in_string:
                        if char == "{":
                            brace_count += 1
                        elif char == "}":
                            brace_count -= 1
                            if brace_count == 0:
                                end_idx = i + 1
                                break

                if end_idx != -1:
                    json_str = full_payload[start_brace:end_idx]
                    try:
                        obj = json.loads(json_str)
                        if isinstance(obj, dict) and "itemName" in obj and "value" in obj:
                            name = obj["itemName"].strip()
                            results[name] = obj
                    except Exception:
                        pass

            idx += 11

        return results

    # ------------------------------------------------------------------
    # Disclosure methods
    # ------------------------------------------------------------------

    def fetch_disclosures(
        self,
        company: str | Sequence[str] | None,
        start_date: DateLike,
        end_date: DateLike,
        *,
        subject_oids: list[str] | None = None,
        disclosure_class: DisclosureClass | str | None = None,
    ) -> list[Disclosure]:
        """Fetch company disclosures for the given date range.

        Cross-year date ranges are split automatically along calendar-year
        boundaries, deduplicated by disclosure index, and sorted newest first.

        Parameters
        ----------
        company:
            Single BIST ticker or KAP OID (e.g. ``"THYAO"``), a sequence of
            tickers/OIDs (e.g. ``["THYAO", "EREGL"]``), or ``None`` to fetch
            the all-BIST market disclosure feed.
        start_date:
            Range start (inclusive).  String ``"YYYY-MM-DD"``, ``date``, or
            ``datetime``.
        end_date:
            Range end (inclusive).
        subject_oids:
            Optional list of KAP subject OID strings to filter by.
        disclosure_class:
            Optional :class:`DisclosureClass` enum or code string (e.g.
            ``"ODA"``, ``"FR"``, ``"DG"``, ``"DUY"``, ``"DKB"``).

        Returns
        -------
        list[Disclosure]:
            Disclosures sorted by publication datetime, newest first.
        """
        http = self._require_http()
        start = _parse_date(start_date)
        end = _parse_date(end_date)
        chunks = _iter_year_chunks(start, end)
        member_oids = self._resolve_member_oids(company)
        disc_class = _normalize_disclosure_class(disclosure_class)

        disclosures: list[Disclosure] = []
        for chunk_start, chunk_end in chunks:
            body = MemberDisclosureQueryBody(
                fromDate=_date_str(chunk_start),
                toDate=_date_str(chunk_end),
                mkkMemberOidList=member_oids,
                subjectList=subject_oids or [],
                disclosureClass=disc_class,
            )
            rows = http.post(MEMBER_DISCLOSURE_QUERY_URL, body)
            disclosures.extend(Disclosure.from_row(DisclosureRow.model_validate(r)) for r in rows)

        return _dedupe_and_sort(disclosures)

    def fetch_fund_disclosures(
        self,
        start_date: DateLike,
        end_date: DateLike,
        *,
        fund_code: str | None = None,
        fund_group: FundGroup | str | None = None,
        fund_oids: list[str] | None = None,
        subject_oids: list[str] | None = None,
        disclosure_class: DisclosureClass | str | None = None,
    ) -> list[Disclosure]:
        """Fetch fund disclosures for the given date range.

        Date ranges spanning multiple calendar years or exceeding 90 days are
        automatically chunked into KAP-safe requests, deduplicated by index,
        and sorted newest first.

        Parameters
        ----------
        start_date:
            Range start (inclusive).  String ``"YYYY-MM-DD"``, ``date``, or
            ``datetime``.
        end_date:
            Range end (inclusive).
        fund_code:
            Optional fund code (e.g. ``"THF"``).  Results are filtered
            client-side since the API does not support fund-code filtering.
        fund_group:
            Optional :class:`FundGroup` enum or string (``"YF"``, ``"EYF"``, …).
            When provided, restricts results to that fund type.
        fund_oids:
            Optional list of KAP fund OIDs to filter server-side
            (``fundOidList``).
        subject_oids:
            Optional list of KAP subject OID strings to filter by.
        disclosure_class:
            Optional :class:`DisclosureClass` enum or code string (e.g.
            ``"ODA"``, ``"FR"``, ``"DKB"``).
        """
        http = self._require_http()
        start = _parse_date(start_date)
        end = _parse_date(end_date)
        chunks = _iter_fund_chunks(start, end)
        group = FundGroup(fund_group) if isinstance(fund_group, str) else fund_group
        disc_class = _normalize_disclosure_class(disclosure_class)

        disclosures: list[Disclosure] = []
        for chunk_start, chunk_end in chunks:
            body = FundDisclosureQueryBody(
                fromDate=_date_str(chunk_start),
                toDate=_date_str(chunk_end),
                fundOidList=fund_oids or [],
                fundTypeList=[group.value] if group else [],
                subjectList=subject_oids or [],
                disclosureClass=disc_class,
            )
            rows = http.post(FUND_DISCLOSURE_QUERY_URL, body)
            disclosures.extend(Disclosure.from_row(DisclosureRow.model_validate(r)) for r in rows)

        if fund_code:
            code_upper = fund_code.upper()
            disclosures = [d for d in disclosures if d.fund_code.upper() == code_upper]

        return _dedupe_and_sort(disclosures)

    def fetch_fund_disclosures_by_filter(
        self,
        fund_oid: str,
        subject_oid: str,
        days: int = 365,
    ) -> list[Disclosure]:
        """Fetch fund disclosures using the per-fund filter endpoint.

        Unlike ``byCriteria`` POST calls (which require chunking for large
        ranges), this method uses the
        ``GET /tr/api/disclosure/filter/FILTERYFBF/{fund_oid}/{subject_oid}/{days}``
        endpoint that KAP's own fund-detail page uses.  It has no date-range
        limit and returns only disclosures for the specific fund.

        Parameters
        ----------
        fund_oid:
            The KAP hex OID of the fund (available as ``Fund.oid``).
        subject_oid:
            A :class:`FundSubject` enum value (its string value is the OID).
        days:
            How many calendar days back to search.  KAP typically returns at
            most one year of history; values up to 365 work reliably.
        """
        http = self._require_http()
        url = f"{FUND_DISCLOSURE_FILTER_URL}/{fund_oid}/{subject_oid}/{days}"
        rows = http.get(url)
        disclosures: list[Disclosure] = []
        for item in rows:
            basic_raw = item.get("disclosureBasic") if isinstance(item, dict) else None
            if not basic_raw:
                continue
            basic = FilterDisclosureBasic.model_validate(basic_raw)
            # Re-use the existing Disclosure.from_row path via a DisclosureRow adapter
            row = DisclosureRow(
                disclosureIndex=basic.disclosureIndex,
                publishDate=basic.publishDate,
                fundCode=basic.stockCode,
                kapTitle=basic.companyTitle,
                subject=basic.title,
                summary=basic.summary,
                disclosureType=basic.disclosureType,
                disclosureClass=basic.disclosureClass,
                disclosureCategory=basic.disclosureCategory,
                attachmentCount=basic.attachmentCount,
                year=basic.year,
                isLate=basic.isLate,
                hasAttachment=(basic.attachmentCount or 0) > 0,
            )
            disclosures.append(Disclosure.from_row(row))
        return sorted(disclosures, key=lambda d: d.publish_datetime, reverse=True)

    def fetch_disclosure_detail(
        self,
        disclosure: int | str | Disclosure,
        *,
        as_text: bool = False,
    ) -> str:
        """Fetch a disclosure detail page as raw HTML or extracted plain text.

        Parameters
        ----------
        disclosure:
            Disclosure index (``int`` or numeric ``str``), full URL, or a
            :class:`Disclosure` object.
        as_text:
            When ``True``, strip scripts/styles/markup and return clean plain
            text suitable for search or LLM processing.
        """
        http = self._require_http()
        if isinstance(disclosure, Disclosure):
            url = disclosure.url
        elif isinstance(disclosure, int):
            url = f"{DISCLOSURE_DETAIL_URL}/{disclosure}"
        else:
            value = disclosure.strip()
            if not value:
                raise ValueError("disclosure must not be empty")
            if value.startswith(("http://", "https://")):
                url = value
            else:
                url = f"{DISCLOSURE_DETAIL_URL}/{value}"

        html = http.get_html(url)
        if as_text:
            return KapHttpClient.extract_text(html)
        return html

    def fetch_attachments(self, disclosure_index: int) -> list[Attachment]:
        """Return all attachments for the given disclosure index.

        Uses the ``/tr/api/notification/attachment-detail/{index}`` JSON endpoint.

        Parameters
        ----------
        disclosure_index:
            The ``index`` field from a :class:`Disclosure` object.
        """
        http = self._require_http()
        url = f"{NOTIFICATION_ATTACHMENT_URL}/{disclosure_index}"
        raw_list = http.get(url)

        attachments: list[Attachment] = []
        for item in raw_list:
            for att in item.get("attachments") or []:
                obj_id = att.get("objId", "")
                file_name = att.get("fileName", "")
                # PDF/file download URL pattern on KAP
                att_url = f"{FILE_DOWNLOAD_URL}/{obj_id}" if obj_id else ""
                attachments.append(Attachment(filename=file_name, url=att_url))
        return attachments

    def download_attachment(self, attachment: Attachment | str) -> bytes:
        """Download an attachment file and return its raw bytes.

        Parameters
        ----------
        attachment:
            An :class:`Attachment` object or a direct download URL string.

        Raises
        ------
        ValueError:
            If the attachment URL is empty.
        """
        http = self._require_http()
        url = (attachment.url if isinstance(attachment, Attachment) else attachment).strip()
        if not url:
            raise ValueError("attachment URL must not be empty")
        return http.get_bytes(url, headers={"Referer": f"{BASE_URL}/"})

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _require_http(self) -> KapHttpClient:
        if self._http is None:
            raise RuntimeError("Kap must be used as a context manager: `with Kap() as kap: ...`")
        return self._http

    def _resolve_member_oids(self, company: str | Sequence[str] | None) -> list[str]:
        if company is None:
            return []
        targets = [company] if isinstance(company, str) else list(company)
        oids: list[str] = []
        for item in targets:
            if self._looks_like_oid(item):
                oids.append(item)
            else:
                co = self.find_company(item)
                oids.append(co.oid)
        return oids

    def _load_companies(self) -> None:
        """Fetch KAP member companies by type and swap caches atomically."""
        http = self._require_http()
        # Fetch all member types that list companies
        member_types = ["HT", "YK", "PYS", "BDK", "DCS", "DDK", "DK", "KVH"]
        by_ticker: dict[str, Company] = {}
        by_oid: dict[str, Company] = {}
        for mtype in member_types:
            try:
                rows = http.get(f"{COMPANY_ITEMS_URL}/{mtype}/A")
            except Exception:
                continue
            for raw in rows:
                row = CompanyRow.model_validate(raw)
                company = Company.from_row(row)
                if company.oid:
                    by_oid[company.oid] = company
                if company.ticker:
                    for code in company.ticker.split(","):
                        code = code.strip().upper()
                        if code:
                            by_ticker[code] = company
        with self._cache_lock:
            self._companies_cache = by_ticker
            self._companies_by_oid_cache = by_oid

    @staticmethod
    def _looks_like_oid(value: str) -> bool:
        """Return True if *value* looks like a KAP hex OID (32 hex chars)."""
        return len(value) >= 24 and all(c in "0123456789abcdefABCDEF" for c in value)
