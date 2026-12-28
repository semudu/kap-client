# kap-client

**🇬🇧 English** | [🇹🇷 Türkçe](README.tr.md)

[![PyPI - Version](https://img.shields.io/pypi/v/kap-client.svg)](https://pypi.org/project/kap-client/)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/kap-client.svg)](https://pypi.org/project/kap-client/)
[![PyPI - License](https://img.shields.io/pypi/l/kap-client.svg)](LICENSE)
[![CI](https://github.com/semudu/kap-client/actions/workflows/ci.yml/badge.svg)](https://github.com/semudu/kap-client/actions/workflows/ci.yml)
[![Typed](https://img.shields.io/badge/typing-strict%20%7C%20PEP%20561-blue.svg)](https://peps.python.org/pep-0561/)

**kap-client** is a type-safe, synchronous Python client for [KAP (Kamuyu Aydınlatma Platformu)](https://www.kap.org.tr) — Turkey's Public Disclosure Platform covering **all BIST-listed companies** and **investment funds**.

Fetch company disclosures, live market-wide feeds, financial reports, fund disclosures, general fund metadata, disclosure detail text, and PDF/XLSX attachments through a clean, minimal-dependency Python API.

Looking for LLM/AI coding guidance? See [LLM_USAGE.md](LLM_USAGE.md).

## ✨ Features

- **🏢 BIST company & market feed** — query a single ticker/OID, a list of companies (`["THYAO", "EREGL"]`), or `company=None` for the live **all-BIST** disclosure feed
- **📋 Investment fund disclosures** — search across all KAP fund groups (`YF`, `BYF`, `EYF`, `OKS`, `GMF`, `GSF`, …) with server-side `fund_oids` filtering
- **⚡ Automatic range chunking** — cross-year company ranges and multi-year / >90-day fund ranges are split, deduplicated, and sorted newest-first automatically
- **🔎 Class & subject filtering** — filter with public `DisclosureClass` (`ODA`, `FR`, `DG`, `DUY`, `DKB`) and `FundSubject` enums
- **📄 Disclosure detail & text extraction** — `fetch_disclosure_detail(..., as_text=True)` returns clean plain text ready for search pipelines or LLMs
- **📎 Attachment discovery & download** — `fetch_attachments()` + `download_attachment()` fetch metadata and raw file bytes (PDF, XLSX, ZIP, …)
- **🧭 Fund general metadata** — `fetch_fund_general_info(permalink)` parses KAP's fund info page
- **🚀 Per-fund fast filter endpoint** — `fetch_fund_disclosures_by_filter()` queries a single fund directly by OID without calendar-year limits
- **⏱️ Scheduler / daemon friendly** — configurable `max_retries`, `sleep_on_rate_limit`, `before_request` hook, and `jitter` for external rate-limiters; thread-safe instance caches (`RLock`)
- **🛡️ Strictly typed (PEP 561)** — frozen Pydantic v2 models, `py.typed` marker, `mypy --strict` verified, only `httpx` and `pydantic` dependencies

## 📦 Installation

```bash
pip install kap-client
```

Using `uv` or Poetry:

```bash
uv pip install kap-client
poetry add kap-client
```

Requires **Python 3.10+**.

## 🚀 Quick Start

```python
from kap_client import DisclosureClass, FundGroup, Kap

with Kap() as kap:
    # 1. Single or multiple BIST companies filtered by class
    reports = kap.fetch_disclosures(
        ["THYAO", "EREGL"],
        "2024-01-01",
        "2024-03-31",
        disclosure_class=DisclosureClass.FR,
    )
    for d in reports[:5]:
        print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {d.stock_codes} | {d.subject}")

    # 2. Live all-BIST market feed (company=None) — ideal for alert bots
    oda_feed = kap.fetch_disclosures(
        None,
        "2024-03-01",
        "2024-03-05",
        disclosure_class=DisclosureClass.ODA,
    )
    print(f"{len(oda_feed)} market-wide ODA disclosures")

    # 3. Read disclosure body as plain text
    if reports:
        text = kap.fetch_disclosure_detail(reports[0], as_text=True)
        print(text[:300])

    # 4. Browse active Yatırım Fonları
    funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    print(f"{len(funds)} active YF funds")
```

More runnable scripts are available in [`examples/`](examples/):
- [`examples/bist_company_disclosures.py`](examples/bist_company_disclosures.py)
- [`examples/latest_market_feed.py`](examples/latest_market_feed.py)
- [`examples/fund_reports_and_info.py`](examples/fund_reports_and_info.py)

## 📖 Usage Examples

### Live all-BIST disclosure feed (alert bot pattern)

```python
from datetime import date, timedelta
from kap_client import DisclosureClass, Kap

today = date.today()
yesterday = today - timedelta(days=1)

with Kap() as kap:
    disclosures = kap.fetch_disclosures(
        None,
        yesterday,
        today,
        disclosure_class=DisclosureClass.ODA,
    )
    for d in disclosures:
        print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {d.stock_codes}: {d.subject}")
```

### Multi-year company & fund queries (automatic chunking)

`fetch_disclosures()` automatically splits cross-year ranges along calendar-year boundaries.
`fetch_fund_disclosures()` automatically splits by **both** calendar-year boundaries and 90-day windows, deduplicates by `index`, and sorts newest first.

```python
from kap_client import FundGroup, FundSubject, Kap

with Kap() as kap:
    # Spans multiple years and >90 days — handled automatically
    reports = kap.fetch_fund_disclosures(
        "2024-01-01",
        "2025-02-15",
        fund_group=FundGroup.YATIRIM_FONLARI,
        fund_code="AFA",
        subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
    )
    for d in reports[:5]:
        print(f"[{d.publish_datetime:%Y-%m-%d}] {d.fund_code} | {d.subject}")
```

### Server-side fund filtering & general info

```python
from kap_client import FundGroup, FundSubject, Kap

with Kap() as kap:
    funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    fund = next(f for f in funds if f.code == "AFA")

    # General info page metadata
    if fund.permalink:
        info = kap.fetch_fund_general_info(fund.permalink)
        print(list(info.keys())[:5])

    # Server-side filter via fund_oids
    reports = kap.fetch_fund_disclosures(
        "2024-01-01",
        "2024-03-31",
        fund_group=FundGroup.YATIRIM_FONLARI,
        fund_oids=[fund.oid],
        subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
    )

    # Or use the per-fund GET endpoint (no chunking needed)
    latest = kap.fetch_fund_disclosures_by_filter(
        fund_oid=fund.oid,
        subject_oid=FundSubject.PORTFOY_DAGILIM_RAPORU.value,
        days=365,
    )
```

### Reading detail text & downloading attachments

```python
from pathlib import Path
from kap_client import Kap

with Kap() as kap:
    disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-03-31")
    disc = disclosures[0]

    # Raw HTML or extracted plain text
    plain_text = kap.fetch_disclosure_detail(disc, as_text=True)
    print(plain_text[:500])

    # Discover and download attachments as bytes
    if disc.has_attachment:
        for att in kap.fetch_attachments(disc.index):
            content = kap.download_attachment(att)
            Path(att.filename or f"{disc.index}.pdf").write_bytes(content)
```

### Scheduler / daemon rate-limit controls

When embedding `kap-client` inside a background worker or custom rate limiter, disable internal 429 sleeping and plug in a `before_request` hook:

```python
from kap_client import Kap, RateLimitError

def wait_for_token() -> None:
    # e.g. acquire from your own token bucket
    ...

with Kap(
    timeout=20.0,
    max_retries=1,
    sleep_on_rate_limit=False,
    before_request=wait_for_token,
    jitter=(0.0, 0.0),
) as kap:
    try:
        rows = kap.fetch_disclosures(None, "2024-03-01", "2024-03-02")
    except RateLimitError as exc:
        print(f"Queue retry after {exc.retry_after}s")
```

### Export to Pandas

```python
import pandas as pd
from kap_client import Kap

with Kap() as kap:
    disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-12-31")

df = pd.DataFrame(
    [
        {
            "date": d.publish_datetime.date(),
            "ticker": d.stock_codes,
            "class": d.disclosure_class,
            "subject": d.subject,
            "has_attachment": d.has_attachment,
            "is_corrective": d.is_corrective,
            "url": d.url,
        }
        for d in disclosures
    ]
)
print(df.head())
```

### Error handling

```python
from kap_client import (
    CompanyNotFoundError,
    EmptyResponseError,
    Kap,
    KapError,
    RateLimitError,
)

try:
    with Kap() as kap:
        co = kap.find_company("XXXXXX")
        disclosures = kap.fetch_disclosures(co.oid, "2024-01-01", "2024-03-31")
except CompanyNotFoundError as e:
    print(f"Ticker not found: {e.ticker}")
except EmptyResponseError:
    print("No disclosures in selected date range")
except RateLimitError as e:
    print(f"Rate limited. Retry after {e.retry_after} seconds")
except KapError as e:
    print(f"KAP error: {e}")
```

## 📚 API Reference

### `Kap(timeout=30.0, *, max_retries=3, sleep_on_rate_limit=True, before_request=None, jitter=None)`

Context manager owning the HTTP session and thread-safe (`RLock`) instance caches.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `timeout` | `float` | `30.0` | Per-request timeout in seconds |
| `max_retries` | `int` | `3` | Maximum attempts per HTTP request (`>= 1`) |
| `sleep_on_rate_limit` | `bool` | `True` | Sleep and retry on HTTP 429; set `False` to raise `RateLimitError` immediately |
| `before_request` | `Callable[[], None] \| None` | `None` | Callback executed before each outgoing attempt |
| `jitter` | `tuple[float, float] \| None` | `None` | Pre-request delay range `(min_s, max_s)` on first attempt |

### Methods

| Method | Description |
|--------|-------------|
| `fetch_companies(*, refresh=False) -> list[Company]` | All KAP-registered companies (cached per instance) |
| `find_company(ticker, *, refresh=False) -> Company` | Case-insensitive ticker → `Company` lookup |
| `fetch_funds(fund_group, *, include_liquidated=False, refresh=False) -> list[Fund]` | Active (and optionally liquidated) funds for a `FundGroup` |
| `fetch_fund_members(fund_group, *, refresh=False) -> list[Company]` | Portfolio management companies for a `FundGroup` |
| `fetch_fund_general_info(permalink) -> dict[str, Any]` | Parsed general metadata from a fund's KAP info page (resolves Next.js RSC `$xx` chunks) |
| `fetch_fund_summary(permalink) -> FundSummary` | Pinned official documents (`IZAHNAME`, `BILGI_FORMU`, `ICTUZUK`, …) and summary metadata |
| `fetch_disclosures(company, start_date, end_date, *, subject_oids=None, disclosure_class=None) -> list[Disclosure]` | Company / multi-company / all-BIST (`None`) disclosures with automatic cross-year chunking |
| `fetch_fund_disclosures(start_date, end_date, *, fund_code=None, fund_group=None, fund_oids=None, subject_oids=None, disclosure_class=None) -> list[Disclosure]` | Fund disclosures with automatic year + 90-day chunking |
| `fetch_fund_disclosures_by_filter(fund_oid, subject_oid, days=365) -> list[Disclosure]` | Per-fund GET filter endpoint (no date-range limit) |
| `fetch_disclosure_detail(disclosure, *, as_text=False, use_export=False) -> str` | Raw HTML or clean extracted text (`use_export=True` uses KAP's navbar-free export HTML) |
| `fetch_disclosure_tables(disclosure) -> list[list[list[str]]]` | Structured HTML tables from KAP's clean export endpoint (ideal for TER/TGO & commission filings) |
| `fetch_expected_fund_disclosures(*, fund_group=None, fund_oids=None, member_oids=None) -> list[ExpectedDisclosure]` | Scheduled upcoming fund disclosure calendar |
| `fetch_expected_company_disclosures(company=None, *, start_date=None, end_date=None) -> list[ExpectedDisclosure]` | Scheduled upcoming BIST company disclosure calendar |
| `fetch_live_disclosures() -> list[LiveDisclosure]` | Lightweight market-wide live KAP feed |
| `fetch_attachments(disclosure_index) -> list[Attachment]` | Attachment metadata and direct download URLs |
| `download_attachment(attachment) -> bytes` | Downloads raw bytes for an `Attachment` or URL string |
| `download_annual_archive(oid, year) -> bytes` | Downloads KAP's annual ZIP archive of disclosure texts for an entity OID |

### Enums

- **`DisclosureClass`**: `ODA` (Özel Durum Açıklamaları), `FR` (Finansal Raporlar), `DG` (Diğer Bildirimler), `DUY` (Duyurular), `DKB` (Yatırım Fonları / Diğer Kuruluş Bildirimleri)
- **`FundGroup`**: `BYF`, `YF`, `EYF`, `OKS`, `YYF`, `VFF`, `KFF`, `GMF`, `GSF`, `PFF`, `TEYF`
- **`FundSubject`**: 30+ KAP fund disclosure subject OIDs (e.g. `PORTFOY_DAGILIM_RAPORU`, `IZAHNAME`, `YATIRIMCI_BILGI_FORMU`, `OZEL_DURUM_ACIKLAMASI`, …)

### Domain Models (frozen Pydantic v2)

- **`Disclosure`**: `index`, `publish_datetime`, `company_name`, `fund_code`, `stock_codes`, `subject`, `summary`, `disclosure_type`, `disclosure_class`, `has_attachment`, `is_late`, `is_corrective`, `is_english`, `url`
- **`Attachment`**: `filename`, `url`
- **`Company`**: `oid`, `name`, `ticker`
- **`Fund`**: `oid`, `code`, `title`, `fund_type`, `fund_group`, `is_active`, `permalink`
- **`FundSummary`** / **`FundDocument`**: pinned official fund documents (`latest_document("BILGI_FORMU")`, `latest_document("IZAHNAME")`, …)
- **`ExpectedDisclosure`**: `start_date`, `end_date`, `subject`, `year`, `rule_type`, `fund_code`, `fund_name`, `company_title`, `stock_code`
- **`LiveDisclosure`**: `index`, `publish_datetime`, `title`, `subject`, `summary`, `url`

### Exceptions

- `KapError` — base exception
- `RateLimitError` — HTTP 429 (`.retry_after: float | None`)
- `EmptyResponseError` — empty API response list
- `CompanyNotFoundError` — unknown BIST ticker (`.ticker: str`)

## 🔗 Ecosystem

- **[tefas-client](https://github.com/semudu/tefas-client)** — Python client for TEFAS & BEFAS Turkish investment fund prices, sizes, and asset allocations
- **[fon-mcp](https://github.com/semudu/fon-mcp)** — MCP server combining `tefas-client` and `kap-client` for LLM-powered fund research

## 🛠️ Development

```bash
git clone https://github.com/semudu/kap-client.git
cd kap-client
pip install -e ".[dev]"
ruff check src tests examples
ruff format --check src tests examples
mypy src
pytest -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## License

MIT
