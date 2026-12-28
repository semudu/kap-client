"""Integration-style tests for the Kap facade (all HTTP mocked)."""

from __future__ import annotations

import json

import pytest
from pytest_httpx import HTTPXMock

from kap_client import (
    Attachment,
    Disclosure,
    DisclosureClass,
    FundGroup,
    FundSubject,
    Kap,
    RateLimitError,
)
from kap_client._endpoints import (
    BASE_URL,
    COMPANY_ITEMS_URL,
    FILE_DOWNLOAD_URL,
    FUND_DISCLOSURE_QUERY_URL,
    FUND_LIST_URL,
    FUND_MEMBERS_URL,
    MEMBER_DISCLOSURE_QUERY_URL,
    NOTIFICATION_ATTACHMENT_URL,
)
from kap_client.exceptions import CompanyNotFoundError

DISCLOSURE_URL_PREFIX = f"{BASE_URL}/tr/Bildirim/"
# Companies are fetched from COMPANY_ITEMS_URL/{mtype}/A; HT is the first type.
COMPANY_HT_URL = f"{COMPANY_ITEMS_URL}/HT/A"


# ---------------------------------------------------------------------------
# fetch_companies
# ---------------------------------------------------------------------------


def test_fetch_companies(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap:
        companies = kap.fetch_companies()
    assert len(companies) >= 2
    names = [c.name for c in companies]
    assert "TÜRK HAVA YOLLARI A.O." in names


def test_fetch_companies_cached(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    """Second call must not make a new HTTP request."""
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap:
        kap.fetch_companies()
        companies = kap.fetch_companies()  # should hit cache
    assert len(companies) > 0


def test_fetch_companies_refresh(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap:
        kap.fetch_companies()
        kap.fetch_companies(refresh=True)  # forces second HTTP call


# ---------------------------------------------------------------------------
# find_company
# ---------------------------------------------------------------------------


def test_find_company_by_ticker(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap:
        co = kap.find_company("THYAO")
    assert co.ticker == "THYAO"
    assert co.oid != ""


def test_find_company_case_insensitive(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap:
        co = kap.find_company("thyao")
    assert co.ticker == "THYAO"


def test_find_company_not_found(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    with Kap() as kap, pytest.raises(CompanyNotFoundError, match="XXXX"):
        kap.find_company("XXXX")


# ---------------------------------------------------------------------------
# fetch_funds
# ---------------------------------------------------------------------------


def test_fetch_funds_active(httpx_mock: HTTPXMock, fund_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=f"{FUND_LIST_URL}/YF/Y", json=fund_list_json)
    with Kap() as kap:
        funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    assert len(funds) == len(fund_list_json)
    assert all(f.fund_group == FundGroup.YATIRIM_FONLARI for f in funds)


def test_fetch_funds_cached(httpx_mock: HTTPXMock, fund_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=f"{FUND_LIST_URL}/YF/Y", json=fund_list_json)
    with Kap() as kap:
        kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
        funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)  # from cache
    assert len(funds) > 0


def test_fetch_funds_include_liquidated(httpx_mock: HTTPXMock, fund_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=f"{FUND_LIST_URL}/YF/Y", json=fund_list_json)
    liq_fund = [{**fund_list_json[0], "fundCode": "ZZZ", "isActive": False}]
    httpx_mock.add_response(method="GET", url=f"{FUND_LIST_URL}/YF/T", json=liq_fund)
    with Kap() as kap:
        funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI, include_liquidated=True)
    assert len(funds) == len(fund_list_json) + 1


def test_fetch_funds_string_group(httpx_mock: HTTPXMock, fund_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=f"{FUND_LIST_URL}/YF/Y", json=fund_list_json)
    with Kap() as kap:
        funds = kap.fetch_funds("YF")
    assert len(funds) > 0


# ---------------------------------------------------------------------------
# fetch_fund_members
# ---------------------------------------------------------------------------


def test_fetch_fund_members(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=f"{FUND_MEMBERS_URL}/YF", json=company_list_json)
    with Kap() as kap:
        members = kap.fetch_fund_members(FundGroup.YATIRIM_FONLARI)
    assert len(members) > 0
    assert all(hasattr(m, "oid") for m in members)


# ---------------------------------------------------------------------------
# fetch_disclosures
# ---------------------------------------------------------------------------


def test_fetch_disclosures_by_ticker(
    httpx_mock: HTTPXMock, company_list_json: list, company_disclosures_json: list
) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    httpx_mock.add_response(
        method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=company_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-12-31")
    assert len(disclosures) == len(company_disclosures_json)
    # Should be sorted newest first
    dates = [d.publish_datetime for d in disclosures]
    assert dates == sorted(dates, reverse=True)


def test_fetch_disclosures_by_oid(httpx_mock: HTTPXMock, company_disclosures_json: list) -> None:
    """If an OID is passed directly, no company lookup should occur."""
    oid = "4028e4a252438b3301524396b9510024"
    httpx_mock.add_response(
        method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=company_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_disclosures(oid, "2024-01-01", "2024-12-31")
    assert len(disclosures) == len(company_disclosures_json)


def test_fetch_disclosures_empty(httpx_mock: HTTPXMock, company_list_json: list) -> None:
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    httpx_mock.add_response(method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=[])
    with Kap() as kap:
        disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-01-02")
    assert disclosures == []


# ---------------------------------------------------------------------------
# fetch_fund_disclosures
# ---------------------------------------------------------------------------


def test_fetch_fund_disclosures(httpx_mock: HTTPXMock, fund_disclosures_json: list) -> None:
    httpx_mock.add_response(
        method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=fund_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-03-01",
            "2024-03-31",
            fund_group=FundGroup.YATIRIM_FONLARI,
        )
    assert len(disclosures) == len(fund_disclosures_json)


def test_fetch_fund_disclosures_fund_code_populated(
    httpx_mock: HTTPXMock, fund_disclosures_json: list
) -> None:
    """Disclosure.fund_code is populated from the fundCode field."""
    httpx_mock.add_response(
        method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=fund_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-03-01",
            "2024-03-31",
            fund_group=FundGroup.YATIRIM_FONLARI,
        )
    assert all(d.fund_code == "AFA" for d in disclosures)


def test_fetch_fund_disclosures_fund_code_filter(
    httpx_mock: HTTPXMock, fund_disclosures_json: list
) -> None:
    """fund_code kwarg filters results by fund code (case-insensitive)."""
    # Add an extra row with a different fund code to the response
    mixed = fund_disclosures_json + [
        {
            **fund_disclosures_json[0],
            "disclosureIndex": 1111111,
            "fundCode": "THF",
            "kapTitle": "HALK PORTFÖY TEMATİK FONU",
        }
    ]
    httpx_mock.add_response(method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=mixed)
    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-03-01",
            "2024-03-31",
            fund_group=FundGroup.YATIRIM_FONLARI,
            fund_code="AFA",
        )
    assert all(d.fund_code == "AFA" for d in disclosures)


def test_fetch_fund_disclosures_summary_populated(
    httpx_mock: HTTPXMock, fund_disclosures_json: list
) -> None:
    """Disclosure.summary is populated when the API returns a non-empty summary."""
    httpx_mock.add_response(
        method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=fund_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-03-01",
            "2024-03-31",
            fund_group=FundGroup.YATIRIM_FONLARI,
        )
    portfoy = next(d for d in disclosures if d.subject == "Portföy Dağılım Raporu")
    assert portfoy.summary == "Mart 2024 portföy dağılım raporu."


def test_fetch_fund_disclosures_subject_filter(
    httpx_mock: HTTPXMock, fund_disclosures_json: list
) -> None:
    """subject_oids kwarg is forwarded in the request body."""
    httpx_mock.add_response(
        method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=fund_disclosures_json[:1]
    )
    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-03-01",
            "2024-03-31",
            fund_group=FundGroup.YATIRIM_FONLARI,
            subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
        )
    assert len(disclosures) == 1
    assert disclosures[0].subject == "Portföy Dağılım Raporu"


# ---------------------------------------------------------------------------
# fetch_attachments
# ---------------------------------------------------------------------------


def test_fetch_attachments(httpx_mock: HTTPXMock, attachment_json: list) -> None:
    """fetch_attachments uses the JSON attachment-detail endpoint."""
    httpx_mock.add_response(
        method="GET",
        url=f"{NOTIFICATION_ATTACHMENT_URL}/1234567",
        json=attachment_json,
    )
    with Kap() as kap:
        attachments = kap.fetch_attachments(1234567)
    assert len(attachments) == 1
    assert attachments[0].filename == "AFA_2024.01.pdf"
    assert attachments[0].url == f"{FILE_DOWNLOAD_URL}/4028328d9d4a0485019d4ee4bddd3a5e"
    assert attachments[0].url.startswith("https://")


def test_fetch_attachments_no_attachments(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{NOTIFICATION_ATTACHMENT_URL}/9999999",
        json=[],
    )
    with Kap() as kap:
        attachments = kap.fetch_attachments(9999999)
    assert attachments == []


# ---------------------------------------------------------------------------
# Context manager guard
# ---------------------------------------------------------------------------


def test_kap_requires_context_manager() -> None:
    kap = Kap()
    with pytest.raises(RuntimeError, match="context manager"):
        kap.fetch_companies()


# ---------------------------------------------------------------------------
# Multi-company, market feed, DisclosureClass & chunking
# ---------------------------------------------------------------------------


def test_fetch_disclosures_market_feed(
    httpx_mock: HTTPXMock, company_disclosures_json: list
) -> None:
    """company=None fetches all-BIST market feed with empty mkkMemberOidList."""
    httpx_mock.add_response(
        method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=company_disclosures_json
    )
    with Kap() as kap:
        disclosures = kap.fetch_disclosures(
            None,
            "2024-03-01",
            "2024-03-31",
            disclosure_class=DisclosureClass.ODA,
        )
    assert len(disclosures) == len(company_disclosures_json)
    req = httpx_mock.get_requests()[0]
    body = json.loads(req.content)
    assert body["mkkMemberOidList"] == []
    assert body["disclosureClass"] == "ODA"


def test_fetch_disclosures_multi_company(
    httpx_mock: HTTPXMock, company_list_json: list, company_disclosures_json: list
) -> None:
    """Sequence of tickers and OIDs resolves tickers and preserves OIDs."""
    raw_oid = "4028e4a252438b3301524396b951ffff"
    httpx_mock.add_response(method="GET", url=COMPANY_HT_URL, json=company_list_json)
    httpx_mock.add_response(
        method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=company_disclosures_json
    )
    with Kap() as kap:
        kap.fetch_disclosures(["THYAO", raw_oid], "2024-03-01", "2024-03-31")
    post_reqs = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(post_reqs) == 1
    body = json.loads(post_reqs[0].content)
    assert body["mkkMemberOidList"] == ["4028e4a252438b3301524396b9510024", raw_oid]


def test_fetch_disclosures_cross_year_chunking_and_dedupe(
    httpx_mock: HTTPXMock, company_disclosures_json: list
) -> None:
    """Cross-year company range splits by calendar year, deduplicates, and sorts."""
    row_2023 = {
        **company_disclosures_json[0],
        "disclosureIndex": 100,
        "publishDate": "2023-12-20 10:00:00",
    }
    row_dup = {
        **company_disclosures_json[0],
        "disclosureIndex": 200,
        "publishDate": "2024-01-10 10:00:00",
    }
    httpx_mock.add_response(
        method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=[row_2023, row_dup]
    )
    httpx_mock.add_response(method="POST", url=MEMBER_DISCLOSURE_QUERY_URL, json=[row_dup])

    with Kap() as kap:
        disclosures = kap.fetch_disclosures(None, "2023-11-15", "2024-02-15")

    post_reqs = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(post_reqs) == 2
    ranges = [
        (json.loads(r.content)["fromDate"], json.loads(r.content)["toDate"]) for r in post_reqs
    ]
    assert ranges == [("2023-11-15", "2023-12-31"), ("2024-01-01", "2024-02-15")]
    assert [d.index for d in disclosures] == [200, 100]


def test_fetch_fund_disclosures_cross_year_and_90d_chunking(
    httpx_mock: HTTPXMock, fund_disclosures_json: list
) -> None:
    """Cross-year range splits on both year boundary and 90-day windows."""
    row_1 = {
        **fund_disclosures_json[0],
        "disclosureIndex": 10,
        "publishDate": "2024-11-10 09:00:00",
    }
    row_2 = {
        **fund_disclosures_json[0],
        "disclosureIndex": 20,
        "publishDate": "2025-01-20 09:00:00",
    }
    httpx_mock.add_response(method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=[row_1, row_2])
    httpx_mock.add_response(method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=[row_2])

    with Kap() as kap:
        disclosures = kap.fetch_fund_disclosures(
            "2024-11-01",
            "2025-02-15",
            fund_group=FundGroup.YATIRIM_FONLARI,
            fund_oids=["abc123"],
            disclosure_class=DisclosureClass.DKB,
        )

    post_reqs = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(post_reqs) == 2
    bodies = [json.loads(r.content) for r in post_reqs]
    assert [(b["fromDate"], b["toDate"]) for b in bodies] == [
        ("2024-11-01", "2024-12-31"),
        ("2025-01-01", "2025-02-15"),
    ]
    assert all(b["fundOidList"] == ["abc123"] for b in bodies)
    assert all(b["disclosureClass"] == "DKB" for b in bodies)
    assert [d.index for d in disclosures] == [20, 10]


def test_fetch_fund_disclosures_full_year_chunks_at_90_days(
    httpx_mock: HTTPXMock,
) -> None:
    """Full 2024 (366 days) splits into 5 chunks of <= 90 days."""
    for _ in range(5):
        httpx_mock.add_response(method="POST", url=FUND_DISCLOSURE_QUERY_URL, json=[])
    with Kap() as kap:
        kap.fetch_fund_disclosures("2024-01-01", "2024-12-31")
    post_reqs = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(post_reqs) == 5
    ranges = [
        (json.loads(r.content)["fromDate"], json.loads(r.content)["toDate"]) for r in post_reqs
    ]
    assert ranges == [
        ("2024-01-01", "2024-03-30"),
        ("2024-03-31", "2024-06-28"),
        ("2024-06-29", "2024-09-26"),
        ("2024-09-27", "2024-12-25"),
        ("2024-12-26", "2024-12-31"),
    ]


def test_fetch_disclosures_invalid_date_range() -> None:
    with Kap() as kap:
        with pytest.raises(ValueError, match="start_date"):
            kap.fetch_disclosures("THYAO", "2024-05-01", "2024-04-01")
        with pytest.raises(ValueError, match="start_date"):
            kap.fetch_fund_disclosures("2024-05-01", "2024-04-01")


# ---------------------------------------------------------------------------
# fetch_disclosure_detail & download_attachment
# ---------------------------------------------------------------------------


def test_fetch_disclosure_detail_variants(
    httpx_mock: HTTPXMock, company_disclosures_json: list
) -> None:
    from kap_client._endpoints import DisclosureRow

    url = f"{DISCLOSURE_URL_PREFIX}1234567"
    html = "<html><head><style>body{}</style></head><body><script>x=1</script><div>Önemli Açıklama</div></body></html>"
    for _ in range(3):
        httpx_mock.add_response(method="GET", url=url, text=html)

    disc = Disclosure.from_row(DisclosureRow.model_validate(company_disclosures_json[0]))
    with Kap() as kap:
        raw_html = kap.fetch_disclosure_detail(1234567)
        text_from_disc = kap.fetch_disclosure_detail(disc, as_text=True)
        text_from_url = kap.fetch_disclosure_detail(url, as_text=True)

    assert "<div>Önemli Açıklama</div>" in raw_html
    assert text_from_disc == "Önemli Açıklama"
    assert text_from_url == "Önemli Açıklama"


def test_download_attachment_and_referer(httpx_mock: HTTPXMock) -> None:
    url = f"{FILE_DOWNLOAD_URL}/obj123"
    httpx_mock.add_response(method="GET", url=url, content=b"PDFDATA")
    httpx_mock.add_response(method="GET", url=url, content=b"PDFDATA2")

    att = Attachment(filename="report.pdf", url=url)
    with Kap() as kap:
        b1 = kap.download_attachment(att)
        b2 = kap.download_attachment(url)
        with pytest.raises(ValueError, match="empty"):
            kap.download_attachment("")

    assert b1 == b"PDFDATA"
    assert b2 == b"PDFDATA2"
    reqs = httpx_mock.get_requests()
    assert reqs[0].headers["Referer"] == f"{BASE_URL}/"


def test_kap_forwards_daemon_controls(httpx_mock: HTTPXMock) -> None:
    calls = 0

    def hook() -> None:
        nonlocal calls
        calls += 1

    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        status_code=429,
        headers={"Retry-After": "12"},
    )
    with (
        Kap(
            max_retries=3,
            sleep_on_rate_limit=False,
            before_request=hook,
            jitter=(0.0, 0.0),
        ) as kap,
        pytest.raises(RateLimitError) as exc_info,
    ):
        kap.fetch_disclosures(None, "2024-03-01", "2024-03-02")

    assert exc_info.value.retry_after == 12.0
    assert calls == 1
    assert len(httpx_mock.get_requests()) == 1
