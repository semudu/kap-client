"""Tests for KapHttpClient."""

from __future__ import annotations

import pytest
from pytest_httpx import HTTPXMock

from kap_client._client import KapHttpClient
from kap_client._endpoints import FUND_LIST_URL, MEMBER_DISCLOSURE_QUERY_URL
from kap_client.exceptions import KapError, RateLimitError

# ---------------------------------------------------------------------------
# POST tests
# ---------------------------------------------------------------------------


def test_post_returns_list(httpx_mock: HTTPXMock, company_disclosures_json: list) -> None:
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        json=company_disclosures_json,
    )
    with KapHttpClient() as client:
        result = client.post(MEMBER_DISCLOSURE_QUERY_URL, {})
    assert result == company_disclosures_json


def test_post_unwraps_data_envelope(httpx_mock: HTTPXMock) -> None:
    """If the API wraps its list in a 'data' key, the client unwraps it."""
    payload = [{"disclosureIndex": 1, "publishDate": "2024-01-01 00:00:00"}]
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        json={"data": payload, "total": 1},
    )
    with KapHttpClient() as client:
        result = client.post(MEMBER_DISCLOSURE_QUERY_URL, {})
    assert result == payload


def test_post_raises_on_http_error(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        status_code=503,
        text="Service Unavailable",
    )
    with KapHttpClient() as client, pytest.raises(KapError, match="HTTP 503"):
        client.post(MEMBER_DISCLOSURE_QUERY_URL, {})


def test_post_raises_rate_limit_after_retries(httpx_mock: HTTPXMock) -> None:
    # Add 3 consecutive 429 responses (matches _MAX_RETRIES)
    for _ in range(3):
        httpx_mock.add_response(
            method="POST",
            url=MEMBER_DISCLOSURE_QUERY_URL,
            status_code=429,
            headers={"Retry-After": "5"},
        )
    with KapHttpClient() as client, pytest.raises(RateLimitError) as exc_info:
        client.post(MEMBER_DISCLOSURE_QUERY_URL, {})
    assert exc_info.value.retry_after == 5.0


def test_post_retries_on_429_then_succeeds(
    httpx_mock: HTTPXMock, company_disclosures_json: list
) -> None:
    """Client should retry on 429 and succeed on the next attempt."""
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        status_code=429,
        headers={"Retry-After": "0"},
    )
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        json=company_disclosures_json,
    )
    with KapHttpClient(timeout=5.0) as client:
        result = client.post(MEMBER_DISCLOSURE_QUERY_URL, {})
    assert len(result) == len(company_disclosures_json)


def test_post_raises_on_invalid_json(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        text="not json",
        headers={"Content-Type": "text/html"},
    )
    with KapHttpClient() as client, pytest.raises(KapError, match="Invalid JSON"):
        client.post(MEMBER_DISCLOSURE_QUERY_URL, {})


# ---------------------------------------------------------------------------
# GET tests
# ---------------------------------------------------------------------------


def test_get_returns_list(httpx_mock: HTTPXMock, fund_list_json: list) -> None:
    url = f"{FUND_LIST_URL}/YF/Y"
    httpx_mock.add_response(method="GET", url=url, json=fund_list_json)
    with KapHttpClient() as client:
        result = client.get(url)
    assert result == fund_list_json


def test_get_raises_on_http_error(httpx_mock: HTTPXMock) -> None:
    url = f"{FUND_LIST_URL}/YF/Y"
    httpx_mock.add_response(method="GET", url=url, status_code=404, text="Not Found")
    with KapHttpClient() as client, pytest.raises(KapError, match="HTTP 404"):
        client.get(url)


# ---------------------------------------------------------------------------
# HTML GET tests
# ---------------------------------------------------------------------------


def test_get_html_returns_text(httpx_mock: HTTPXMock, disclosure_detail_html: str) -> None:
    url = "https://www.kap.org.tr/tr/Bildirim/1234567"
    httpx_mock.add_response(method="GET", url=url, text=disclosure_detail_html)
    with KapHttpClient() as client:
        html = client.get_html(url)
    assert "<html" in html


# ---------------------------------------------------------------------------
# HTML parser tests
# ---------------------------------------------------------------------------


def test_attachment_parser_extracts_api_links(disclosure_detail_html: str) -> None:
    links = KapHttpClient.parse_attachment_links(disclosure_detail_html)
    # Should find the /tr/api/ links but not navigation links
    hrefs = [href for _, href in links]
    assert any("/tr/api/" in h for h in hrefs)
    assert not any(h == "#" for h in hrefs)


def test_attachment_parser_no_links() -> None:
    html = "<html><body><p>No attachments here.</p></body></html>"
    links = KapHttpClient.parse_attachment_links(html)
    assert links == []


# ---------------------------------------------------------------------------
# Context manager
# ---------------------------------------------------------------------------


def test_client_requires_context_manager() -> None:
    client = KapHttpClient()
    with pytest.raises(RuntimeError, match="context manager"):
        client.post(MEMBER_DISCLOSURE_QUERY_URL, {})

    with pytest.raises(RuntimeError, match="context manager"):
        client.get(MEMBER_DISCLOSURE_QUERY_URL)

    with pytest.raises(RuntimeError, match="context manager"):
        client.get_html("https://www.kap.org.tr/tr/Bildirim/1")

    with pytest.raises(RuntimeError, match="context manager"):
        client.get_bytes("https://www.kap.org.tr/tr/api/file/download/abc")


# ---------------------------------------------------------------------------
# Daemon controls & binary download
# ---------------------------------------------------------------------------


def test_max_retries_validation() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        KapHttpClient(max_retries=0)


def test_sleep_on_rate_limit_false_raises_immediately(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        url=MEMBER_DISCLOSURE_QUERY_URL,
        status_code=429,
        headers={"Retry-After": "45"},
    )
    with (
        KapHttpClient(max_retries=3, sleep_on_rate_limit=False) as client,
        pytest.raises(RateLimitError) as exc_info,
    ):
        client.post(MEMBER_DISCLOSURE_QUERY_URL, {})
    assert exc_info.value.retry_after == 45.0
    assert len(httpx_mock.get_requests()) == 1


def test_custom_max_retries(httpx_mock: HTTPXMock) -> None:
    for _ in range(2):
        httpx_mock.add_response(
            method="GET",
            url=f"{FUND_LIST_URL}/YF/Y",
            status_code=429,
            headers={"Retry-After": "1"},
        )
    with KapHttpClient(max_retries=2) as client, pytest.raises(RateLimitError):
        client.get(f"{FUND_LIST_URL}/YF/Y")
    assert len(httpx_mock.get_requests()) == 2


def test_before_request_hook_called_on_all_methods(httpx_mock: HTTPXMock) -> None:
    calls = 0

    def hook() -> None:
        nonlocal calls
        calls += 1

    post_url = MEMBER_DISCLOSURE_QUERY_URL
    get_url = f"{FUND_LIST_URL}/YF/Y"
    html_url = "https://www.kap.org.tr/tr/Bildirim/1"
    bin_url = "https://www.kap.org.tr/tr/api/file/download/xyz"

    httpx_mock.add_response(method="POST", url=post_url, json=[])
    httpx_mock.add_response(method="GET", url=get_url, json=[])
    httpx_mock.add_response(method="GET", url=html_url, text="<html><body>ok</body></html>")
    httpx_mock.add_response(method="GET", url=bin_url, content=b"%PDF-1.4")

    with KapHttpClient(before_request=hook, jitter=(0.0, 0.0)) as client:
        client.post(post_url, {})
        client.get(get_url)
        client.get_html(html_url)
        data = client.get_bytes(bin_url)

    assert data == b"%PDF-1.4"
    assert calls == 4


def test_get_bytes_raises_on_http_error(httpx_mock: HTTPXMock) -> None:
    bin_url = "https://www.kap.org.tr/tr/api/file/download/missing"
    httpx_mock.add_response(method="GET", url=bin_url, status_code=404, text="Not Found")
    with KapHttpClient() as client, pytest.raises(KapError, match="HTTP 404"):
        client.get_bytes(bin_url)


def test_extract_text_strips_scripts_styles_and_formats_blocks() -> None:
    html = """
    <html>
      <head><style>.a { color: red; }</style></head>
      <body>
        <script>console.log("ignore me");</script>
        <h1>Bildirim Başlığı</h1>
        <p>Birinci   paragraf.</p>
        <table>
          <tr><th>Kalem</th><th>Tutar</th></tr>
          <tr><td>Gelir</td><td>100 TL</td></tr>
        </table>
      </body>
    </html>
    """
    text = KapHttpClient.extract_text(html)
    assert "ignore me" not in text
    assert "color: red" not in text
    assert "Bildirim Başlığı" in text
    assert "Birinci paragraf." in text
    assert "Kalem\tTutar" in text
    assert "Gelir\t100 TL" in text
