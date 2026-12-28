"""Low-level HTTP client for the KAP JSON API.

Wraps ``httpx.Client`` with:
- Browser-like headers required by the KAP WAF
- Configurable retry with exponential back-off and rate-limit hooks
- ``RateLimitError`` on HTTP 429
- ``EmptyResponseError`` when the response list is null or empty (optional guard)
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any, cast

import httpx

from ._endpoints import BASE_URL, REFERER_URL
from .exceptions import EmptyResponseError, KapError, RateLimitError

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_BACKOFF_BASE = 2.0  # seconds; delay = base ** attempt
_REQUEST_JITTER = (0.3, 0.8)  # seconds; random delay before each request to avoid rate limiting
_jitter_range: tuple[float, float] = _REQUEST_JITTER  # patchable in tests

_DEFAULT_HEADERS: dict[str, str] = {
    "Origin": BASE_URL,
    "Referer": REFERER_URL,
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
    "Content-Type": "application/json",
}

_IGNORED_TEXT_TAGS = frozenset({"script", "style", "noscript"})
_BLOCK_TEXT_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "tr",
        "li",
        "section",
        "article",
        "header",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
)
_CELL_TEXT_TAGS = frozenset({"td", "th"})


# ---------------------------------------------------------------------------
# HTML parsers
# ---------------------------------------------------------------------------


class _AttachmentLinkParser(HTMLParser):
    """Extract attachment href values from a KAP disclosure detail page.

    KAP renders attachment links as ``<a href="/tr/api/...">`` elements
    inside the disclosure content div.  We collect every href that points
    to the KAP attachment API (``/tr/api/`` prefix) and is not a fragment.
    """

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []  # [(text, href), ...]
        self._current_text: str = ""
        self._capture: bool = False
        self._current_href: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attr_dict = dict(attrs)
        href = attr_dict.get("href") or ""
        if href and href != "#" and not href.startswith("http"):
            # relative path — attachment candidate
            self._capture = True
            self._current_href = href
            self._current_text = ""

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._current_text += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._capture:
            text = self._current_text.strip()
            if self._current_href:
                self.links.append((text, self._current_href))
            self._capture = False
            self._current_href = ""
            self._current_text = ""


class _DisclosureTextParser(HTMLParser):
    """Extract readable plain text from a KAP disclosure HTML page."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._ignored_depth = 0
        self._row_cell_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in _IGNORED_TEXT_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return
        if tag_lower == "tr":
            self._row_cell_count = 0
            self._parts.append("\n")
        elif tag_lower in _CELL_TEXT_TAGS:
            if self._row_cell_count > 0:
                self._parts.append("\t")
            self._row_cell_count += 1
        elif tag_lower in _BLOCK_TEXT_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in _IGNORED_TEXT_TAGS:
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return
        if self._ignored_depth > 0:
            return
        if tag_lower in _BLOCK_TEXT_TAGS and tag_lower != "br":
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines: list[str] = []
        prev_blank = False
        for line in raw.splitlines():
            normalized = re.sub(r"[ ]+", " ", line)
            normalized = re.sub(r" *\t *", "\t", normalized).strip(" \t")
            if not normalized:
                if lines and not prev_blank:
                    lines.append("")
                prev_blank = True
            else:
                lines.append(normalized)
                prev_blank = False
        return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------


class KapHttpClient:
    """Stateful HTTP client for KAP API requests.

    Intended to be used as a context manager::

        with KapHttpClient() as client:
            rows = client.post(MEMBER_DISCLOSURE_QUERY_URL, body)

    Parameters
    ----------
    timeout:
        Per-request timeout in seconds.
    max_retries:
        Maximum number of attempts per request (must be ``>= 1``).
    sleep_on_rate_limit:
        If ``True`` (default), sleep and retry on HTTP 429 until
        *max_retries* is exhausted.  Set to ``False`` in daemons/schedulers
        that manage their own rate-limit queue so ``RateLimitError`` is raised
        immediately.
    before_request:
        Optional callback invoked before each outgoing HTTP attempt (e.g. a
        token-bucket limiter).
    jitter:
        Optional ``(min_seconds, max_seconds)`` delay applied before the
        first attempt of each request.  Defaults to module-level
        ``_jitter_range``.
    """

    def __init__(
        self,
        timeout: float = _DEFAULT_TIMEOUT,
        *,
        max_retries: int = _MAX_RETRIES,
        sleep_on_rate_limit: bool = True,
        before_request: Callable[[], None] | None = None,
        jitter: tuple[float, float] | None = None,
    ) -> None:
        if max_retries < 1:
            raise ValueError("max_retries must be at least 1")
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep_on_rate_limit = sleep_on_rate_limit
        self._before_request = before_request
        self._jitter = jitter
        self._client: httpx.Client | None = None

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> KapHttpClient:
        self._client = httpx.Client(
            headers=_DEFAULT_HEADERS,
            timeout=self._timeout,
            follow_redirects=True,
        )
        return self

    def __exit__(self, *_: object) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def post(
        self,
        url: str,
        body: Any,
        *,
        raise_on_empty: bool = False,
    ) -> list[dict[str, Any]]:
        """POST *body* (Pydantic model or dict) to *url* and return the response list.

        KAP POST endpoints return either a bare JSON array or a JSON object
        with a ``data`` / ``list`` key.  This method normalises both shapes
        into a plain ``list[dict]``.

        Parameters
        ----------
        url:
            Full endpoint URL.
        body:
            Pydantic model instance or plain dict.
        raise_on_empty:
            If *True*, raise ``EmptyResponseError`` when the list is empty.
        """
        client = self._require_client()
        payload = body.model_dump() if hasattr(body, "model_dump") else body
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            self._pre_request(attempt)
            try:
                response = client.post(url, json=payload)
            except httpx.TimeoutException as exc:
                logger.warning(
                    "KAP request timed out (attempt %d/%d)", attempt + 1, self._max_retries
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue
            except httpx.RequestError as exc:
                logger.warning(
                    "KAP network error %s (attempt %d/%d)", exc, attempt + 1, self._max_retries
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue

            if response.status_code == 429:
                self._handle_rate_limit(response, attempt)
                continue

            if response.status_code != 200:
                raise KapError(
                    f"KAP API returned HTTP {response.status_code}: {response.text[:200]}"
                )

            try:
                data: Any = response.json()
            except Exception as exc:
                raise KapError(f"Invalid JSON from KAP API: {exc}") from exc

            result = self._extract_list(data, url)

            if raise_on_empty and len(result) == 0:
                raise EmptyResponseError(f"KAP returned no data rows for request to {url}")

            return result

        if last_exc is not None:
            raise KapError(f"KAP request failed after {self._max_retries} attempts") from last_exc
        raise KapError(f"KAP request failed after {self._max_retries} attempts")

    def get(
        self,
        url: str,
        *,
        raise_on_empty: bool = False,
    ) -> list[dict[str, Any]]:
        """GET *url* and return the response as a list of dicts.

        Used for KAP endpoints that return JSON arrays directly (e.g. fund list,
        fund members list).
        """
        client = self._require_client()
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            self._pre_request(attempt)
            try:
                response = client.get(url)
            except httpx.TimeoutException as exc:
                logger.warning("KAP GET timed out (attempt %d/%d)", attempt + 1, self._max_retries)
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue
            except httpx.RequestError as exc:
                logger.warning(
                    "KAP GET network error %s (attempt %d/%d)", exc, attempt + 1, self._max_retries
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue

            if response.status_code == 429:
                self._handle_rate_limit(response, attempt)
                continue

            if response.status_code != 200:
                raise KapError(
                    f"KAP API returned HTTP {response.status_code}: {response.text[:200]}"
                )

            try:
                data: Any = response.json()
            except Exception as exc:
                raise KapError(f"Invalid JSON from KAP API: {exc}") from exc

            result = self._extract_list(data, url)

            if raise_on_empty and len(result) == 0:
                raise EmptyResponseError(f"KAP returned no data rows for GET {url}")

            return result

        if last_exc is not None:
            raise KapError(f"KAP request failed after {self._max_retries} attempts") from last_exc
        raise KapError(f"KAP request failed after {self._max_retries} attempts")

    def get_html(self, url: str) -> str:
        """GET *url* and return the raw HTML body as a string.

        Used for disclosure detail pages to parse attachment links or content.
        """
        client = self._require_client()
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            self._pre_request(attempt)
            try:
                response = client.get(url, headers={"Accept": "text/html"})
            except httpx.TimeoutException as exc:
                logger.warning(
                    "KAP HTML GET timed out (attempt %d/%d)", attempt + 1, self._max_retries
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue
            except httpx.RequestError as exc:
                logger.warning(
                    "KAP HTML GET network error %s (attempt %d/%d)",
                    exc,
                    attempt + 1,
                    self._max_retries,
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue

            if response.status_code == 429:
                self._handle_rate_limit(response, attempt)
                continue

            if response.status_code != 200:
                raise KapError(f"KAP returned HTTP {response.status_code} for {url}")

            return response.text

        if last_exc is not None:
            raise KapError(f"KAP request failed after {self._max_retries} attempts") from last_exc
        raise KapError(f"KAP request failed after {self._max_retries} attempts")

    def get_bytes(self, url: str, *, headers: dict[str, str] | None = None) -> bytes:
        """GET *url* and return the raw binary response body.

        Used for downloading disclosure attachments (PDF, XLSX, ZIP, …).
        """
        client = self._require_client()
        req_headers = {"Accept": "*/*"}
        if headers:
            req_headers.update(headers)
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            self._pre_request(attempt)
            try:
                response = client.get(url, headers=req_headers)
            except httpx.TimeoutException as exc:
                logger.warning(
                    "KAP binary GET timed out (attempt %d/%d)", attempt + 1, self._max_retries
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue
            except httpx.RequestError as exc:
                logger.warning(
                    "KAP binary GET network error %s (attempt %d/%d)",
                    exc,
                    attempt + 1,
                    self._max_retries,
                )
                last_exc = exc
                if attempt < self._max_retries - 1:
                    self._sleep_backoff(attempt)
                continue

            if response.status_code == 429:
                self._handle_rate_limit(response, attempt)
                continue

            if response.status_code != 200:
                raise KapError(f"KAP returned HTTP {response.status_code} for {url}")

            return response.content

        if last_exc is not None:
            raise KapError(f"KAP request failed after {self._max_retries} attempts") from last_exc
        raise KapError(f"KAP request failed after {self._max_retries} attempts")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _require_client(self) -> httpx.Client:
        if self._client is None:
            raise RuntimeError("KapHttpClient must be used as a context manager")
        return self._client

    def _pre_request(self, attempt: int) -> None:
        if self._before_request is not None:
            self._before_request()
        if attempt == 0:
            lo, hi = self._jitter if self._jitter is not None else _jitter_range
            if hi > 0:
                time.sleep(random.uniform(lo, hi))

    def _handle_rate_limit(self, response: httpx.Response, attempt: int) -> None:
        retry_after = self._parse_retry_after(response)
        if self._sleep_on_rate_limit and attempt < self._max_retries - 1:
            delay = retry_after if retry_after is not None else _BACKOFF_BASE ** (attempt + 1)
            logger.warning(
                "Rate limited by KAP, waiting %.0fs (attempt %d/%d)",
                delay,
                attempt + 1,
                self._max_retries,
            )
            time.sleep(delay)
            return
        raise RateLimitError(retry_after)

    @staticmethod
    def _extract_list(data: Any, url: str) -> list[dict[str, Any]]:
        """Normalise KAP response shapes into a plain list of dicts."""
        if isinstance(data, list):
            return cast(list[dict[str, Any]], data)
        if isinstance(data, dict):
            # Try common envelope keys
            for key in ("data", "list", "result", "resultList", "items"):
                if key in data and isinstance(data[key], list):
                    return cast(list[dict[str, Any]], data[key])
            # Single-object response — wrap it
            return [cast(dict[str, Any], data)]
        raise KapError(f"Unexpected response shape from {url}: {type(data).__name__}")

    @staticmethod
    def _parse_retry_after(response: httpx.Response) -> float | None:
        header = response.headers.get("Retry-After")
        if header is None:
            return None
        try:
            return float(header)
        except ValueError:
            return None

    @staticmethod
    def _sleep_backoff(attempt: int) -> None:
        time.sleep(_BACKOFF_BASE**attempt)

    # ------------------------------------------------------------------
    # HTML utilities (stateless, accessible without context manager)
    # ------------------------------------------------------------------

    @staticmethod
    def parse_attachment_links(html: str) -> list[tuple[str, str]]:
        """Parse attachment ``(text, href)`` pairs from a KAP disclosure HTML page."""
        parser = _AttachmentLinkParser()
        parser.feed(html)
        return parser.links

    @staticmethod
    def extract_text(html: str) -> str:
        """Extract clean plain text from a KAP disclosure detail HTML page."""
        parser = _DisclosureTextParser()
        parser.feed(html)
        return parser.get_text()
