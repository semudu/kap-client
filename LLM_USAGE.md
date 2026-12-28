# kap-client for LLMs

This document explains how an LLM should use `kap-client` safely and correctly when generating Python code, assistant responses, or automation scripts.

## 1. What `kap-client` is

`kap-client` is a synchronous, strictly typed (`mypy --strict`, PEP 561) Python client for KAP (Kamuyu Aydınlatma Platformu) — Turkey's Public Disclosure Platform covering **both BIST-listed companies and investment funds**.

Primary use cases:
- Fetch BIST company disclosures by ticker, OID, list of tickers/OIDs, or `company=None` (all-BIST market feed)
- Filter disclosures by `DisclosureClass` (`ODA`, `FR`, `DG`, `DUY`, `DKB`) and `FundSubject` OIDs
- Fetch fund disclosures for any fund group (`YF`, `BYF`, `EYF`, `OKS`, `GMF`, `GSF`, …) with automatic multi-year / 90-day chunking and optional server-side `fund_oids`
- Read disclosure detail pages as raw HTML or clean plain text (`as_text=True`)
- List and download disclosure attachments as raw `bytes`
- Browse active/liquidated fund lists, portfolio management companies, and fund general metadata (`fetch_fund_general_info`)

## 2. Install and import

Requires Python 3.10+.

Install:
- `pip install kap-client`
- `uv pip install kap-client`
- `poetry add kap-client`

Public imports (never import from private `kap_client._endpoints`):
- `from kap_client import Kap, DisclosureClass, FundGroup, FundSubject`
- Models: `Disclosure`, `Attachment`, `Company`, `Fund`
- Exceptions: `KapError`, `RateLimitError`, `EmptyResponseError`, `CompanyNotFoundError`

## 3. Core mental model for LLMs

Always use `Kap` as a context manager (`with Kap() as kap:`). All network I/O must happen inside the block; calling methods outside raises `RuntimeError`. Instance caches are thread-safe (`RLock`).

Available methods:
- `kap.fetch_companies(*, refresh=False) -> list[Company]`
- `kap.find_company(ticker, *, refresh=False) -> Company`
- `kap.fetch_funds(fund_group, *, include_liquidated=False, refresh=False) -> list[Fund]`
- `kap.fetch_fund_members(fund_group, *, refresh=False) -> list[Company]`
- `kap.fetch_fund_general_info(permalink) -> dict[str, Any]`
- `kap.fetch_disclosures(company, start_date, end_date, *, subject_oids=None, disclosure_class=None) -> list[Disclosure]`
- `kap.fetch_fund_disclosures(start_date, end_date, *, fund_code=None, fund_group=None, fund_oids=None, subject_oids=None, disclosure_class=None) -> list[Disclosure]`
- `kap.fetch_fund_disclosures_by_filter(fund_oid, subject_oid, days=365) -> list[Disclosure]`
- `kap.fetch_disclosure_detail(disclosure, *, as_text=False) -> str`
- `kap.fetch_attachments(disclosure_index) -> list[Attachment]`
- `kap.download_attachment(attachment) -> bytes`

All returned domain objects are frozen Pydantic v2 models.

## 4. Main API contract

Constructor:
```python
Kap(
    timeout: float = 30.0,
    *,
    max_retries: int = 3,
    sleep_on_rate_limit: bool = True,
    before_request: Callable[[], None] | None = None,
    jitter: tuple[float, float] | None = None,
)
```
- `max_retries`: must be `>= 1`.
- `sleep_on_rate_limit=False`: raise `RateLimitError(retry_after)` immediately on HTTP 429 (recommended for daemons/schedulers with their own queue).
- `before_request`: optional hook called before each outgoing HTTP attempt (e.g. token-bucket limiter).
- `jitter`: optional `(min_s, max_s)` pre-request delay before attempt 0.

### Disclosure methods

- `kap.fetch_disclosures(company, start_date, end_date, *, subject_oids=None, disclosure_class=None) -> list[Disclosure]`
  - `company`: `str` (ticker or OID), `Sequence[str]` (multiple tickers/OIDs), or `None` (all-BIST market feed).
  - Cross-year ranges are split automatically along calendar-year boundaries, deduplicated by `index`, and sorted newest first.
  - `disclosure_class`: `DisclosureClass` enum or code string (`"ODA"`, `"FR"`, `"DG"`, `"DUY"`, `"DKB"`).
  - Raises `ValueError` if `start_date > end_date`.

- `kap.fetch_fund_disclosures(start_date, end_date, *, fund_code=None, fund_group=None, fund_oids=None, subject_oids=None, disclosure_class=None) -> list[Disclosure]`
  - **Automatic chunking:** multi-year and >90-day ranges are automatically split into KAP-safe chunks, deduplicated by `index`, and sorted newest first. No manual year loop is required.
  - `fund_oids`: optional server-side `list[str]` filter (`fundOidList`).
  - `fund_code`: optional client-side case-insensitive filter (e.g. `"AFA"`).
  - `disclosure_class`: optional `DisclosureClass` enum or string.

- `kap.fetch_fund_disclosures_by_filter(fund_oid, subject_oid, days=365) -> list[Disclosure]`
  - Preferred fast single-fund GET endpoint when `Fund.oid` is known.

- `kap.fetch_disclosure_detail(disclosure, *, as_text=False) -> str`
  - Accepts `int` index, numeric `str`, full URL, or `Disclosure`.
  - Set `as_text=True` to strip `<script>`, `<style>`, `<noscript>`, and markup into clean plain text.

- `kap.fetch_attachments(disclosure_index) -> list[Attachment]`
  - Returns `Attachment(filename, url)` metadata.

- `kap.download_attachment(attachment) -> bytes`
  - Accepts `Attachment` or direct download URL string; sends `Referer: https://www.kap.org.tr/`.
  - Raises `ValueError` if URL is empty.

### Fund metadata

- `kap.fetch_fund_general_info(permalink) -> dict[str, Any]`
  - Fetches and parses general fund attributes from `https://www.kap.org.tr/tr/fon-bilgileri/genel/{permalink}`.

## 5. Data objects returned

- `Company`: `oid`, `name`, `ticker`
- `Fund`: `oid`, `code`, `title`, `fund_type`, `fund_group`, `is_active`, `permalink`
- `Disclosure`: `index`, `publish_datetime`, `company_name`, `fund_code`, `stock_codes`, `subject`, `summary`, `disclosure_type`, `disclosure_class`, `has_attachment`, `is_late`, `is_corrective`, `is_english`, `url`
- `Attachment`: `filename`, `url`

## 6. Enums

```python
DisclosureClass.ODA = "ODA"  # Özel Durum Açıklamaları
DisclosureClass.FR  = "FR"   # Finansal Raporlar
DisclosureClass.DG  = "DG"   # Diğer Bildirimler
DisclosureClass.DUY = "DUY"  # Düzenleyici Kurum Bildirimleri / Duyurular
DisclosureClass.DKB = "DKB"  # Yatırım Fonları / Diğer Kuruluş Bildirimleri
```

`FundGroup`: `BYF`, `YF`, `EYF`, `OKS`, `YYF`, `VFF`, `KFF`, `GMF`, `GSF`, `PFF`, `TEYF`.
`FundSubject`: e.g. `PORTFOY_DAGILIM_RAPORU`, `IZAHNAME`, `YATIRIMCI_BILGI_FORMU`, `OZEL_DURUM_ACIKLAMASI`, `FINANSAL_RAPOR`, etc.

## 7. Canonical snippets

All-BIST live market feed:
```python
from kap_client import DisclosureClass, Kap

with Kap() as kap:
    feed = kap.fetch_disclosures(
        None,
        "2024-03-01",
        "2024-03-05",
        disclosure_class=DisclosureClass.ODA,
    )
    for d in feed:
        print(d.stock_codes, d.subject, d.url)
```

Multi-company financial reports + detail text:
```python
from kap_client import DisclosureClass, Kap

with Kap() as kap:
    reports = kap.fetch_disclosures(
        ["THYAO", "EREGL"],
        "2024-01-01",
        "2024-03-31",
        disclosure_class=DisclosureClass.FR,
    )
    if reports:
        text = kap.fetch_disclosure_detail(reports[0], as_text=True)
        print(text[:500])
```

Multi-year fund disclosures (auto-chunked) + attachment download:
```python
from pathlib import Path
from kap_client import FundGroup, FundSubject, Kap

with Kap() as kap:
    funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    fund = next(f for f in funds if f.code == "AFA")

    reports = kap.fetch_fund_disclosures(
        "2024-01-01",
        "2025-02-15",
        fund_group=FundGroup.YATIRIM_FONLARI,
        fund_oids=[fund.oid],
        subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
    )
    if reports and reports[0].has_attachment:
        for att in kap.fetch_attachments(reports[0].index):
            raw = kap.download_attachment(att)
            Path(att.filename or "report.pdf").write_bytes(raw)
```

## 8. Error handling

Catch in order:
1. `CompanyNotFoundError` (`.ticker`)
2. `EmptyResponseError`
3. `RateLimitError` (`.retry_after`)
4. `KapError`

## 9. Guidance for LLM outputs

- Always import `FundSubject`, `FundGroup`, and `DisclosureClass` directly from `kap_client`.
- Do NOT write manual year-loop boilerplate for `fetch_disclosures` or `fetch_fund_disclosures`; both chunk automatically.
- Use `company=None` for market-wide BIST feeds, and a list of tickers/OIDs for batch queries.
- Check `d.has_attachment` before calling `fetch_attachments(d.index)`, and use `download_attachment(att)` to fetch raw bytes.
- If async is requested, wrap calls with `asyncio.to_thread(...)`.
