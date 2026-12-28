# kap-client

[🇬🇧 English](README.md) | **🇹🇷 Türkçe**

[![PyPI - Version](https://img.shields.io/pypi/v/kap-client.svg)](https://pypi.org/project/kap-client/)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/kap-client.svg)](https://pypi.org/project/kap-client/)
[![PyPI - License](https://img.shields.io/pypi/l/kap-client.svg)](LICENSE)
[![CI](https://github.com/semudu/kap-client/actions/workflows/ci.yml/badge.svg)](https://github.com/semudu/kap-client/actions/workflows/ci.yml)
[![Typed](https://img.shields.io/badge/typing-strict%20%7C%20PEP%20561-blue.svg)](https://peps.python.org/pep-0561/)

**kap-client**, [KAP (Kamuyu Aydınlatma Platformu)](https://www.kap.org.tr) için tip güvenli (type-safe), senkron Python istemcisidir. Hem **BIST şirket bildirimlerini** (hisse, bilanço, ÖDA, canlı piyasa akışı) hem de **yatırım fonu bildirimlerini** (YF, BYF, EYF, OKS, GMF, GSF…) tek bir sade arayüzle çekmenizi sağlar.

Yapay zekâ / LLM araçları ile kod üretimi için [LLM_USAGE.md](LLM_USAGE.md) rehberine bakabilirsiniz.

## ✨ Öne Çıkan Özellikler

- **🏢 BIST şirketleri & canlı piyasa akışı** — tek hisse/OID, çoklu şirket listesi (`["THYAO", "EREGL"]`) veya `company=None` ile **tüm BIST** bildirim akışı
- **📋 Yatırım fonu bildirimleri** — tüm KAP fon grupları ve sunucu taraflı `fund_oids` filtreleme
- **⚡ Otomatik tarih parçalama (chunking)** — yıl aşan şirket aralıkları ve çok yıllı / 90 günü aşan fon aralıkları otomatik bölünür, tekilleştirilir ve en yeniden eskiye sıralanır
- **🔎 Sınıf ve konu filtreleri** — public `DisclosureClass` (`ODA`, `FR`, `DG`, `DUY`, `DKB`) ve `FundSubject` enumları
- **📄 Bildirim detay ve düz metin çıkarımı** — `fetch_disclosure_detail(..., as_text=True)` ile HTML temizlenmiş metin
- **📎 Ek listeleme ve dosya indirme** — `fetch_attachments()` + `download_attachment()` ile doğrudan `bytes` indirme (PDF, XLSX, ZIP…)
- **🧭 Fon genel bilgileri** — `fetch_fund_general_info(permalink)` ile KAP fon bilgi sayfası verileri
- **🚀 Fon bazlı hızlı filtre uç noktası** — `fetch_fund_disclosures_by_filter()` ile tek fon için yıl sınırı olmadan hızlı sorgu
- **⏱️ Servis / zamanlayıcı uyumlu** — `max_retries`, `sleep_on_rate_limit`, `before_request`, `jitter` ve thread-safe (`RLock`) önbellek
- **🛡️ Katı tip güvenliği (PEP 561)** — frozen Pydantic v2 modelleri, `py.typed`, `mypy --strict`, yalnızca `httpx` ve `pydantic` bağımlılığı

## 📦 Kurulum

```bash
pip install kap-client
```

`uv` veya Poetry ile:

```bash
uv pip install kap-client
poetry add kap-client
```

**Python 3.10+** gereklidir.

## 🚀 Hızlı Başlangıç

```python
from kap_client import DisclosureClass, FundGroup, Kap

with Kap() as kap:
    # 1. Birden fazla BIST şirketinin finansal raporları
    reports = kap.fetch_disclosures(
        ["THYAO", "EREGL"],
        "2024-01-01",
        "2024-03-31",
        disclosure_class=DisclosureClass.FR,
    )
    for d in reports[:5]:
        print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {d.stock_codes} | {d.subject}")

    # 2. Tüm BIST piyasası Özel Durum Açıklamaları (alarm botları için ideal)
    oda_feed = kap.fetch_disclosures(
        None,
        "2024-03-01",
        "2024-03-05",
        disclosure_class=DisclosureClass.ODA,
    )
    print(f"Toplam {len(oda_feed)} ÖDA bulundu")

    # 3. Bildirim detayını düz metin olarak oku
    if reports:
        text = kap.fetch_disclosure_detail(reports[0], as_text=True)
        print(text[:300])

    # 4. Aktif Yatırım Fonları listesi
    funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    print(f"{len(funds)} aktif YF fonu bulundu")
```

Çalıştırılabilir örnek dosyalar [`examples/`](examples/) klasöründedir:
- [`examples/bist_company_disclosures.py`](examples/bist_company_disclosures.py) — çoklu şirket, finansal rapor ve detay metni okuma
- [`examples/latest_market_feed.py`](examples/latest_market_feed.py) — tüm BIST canlı ÖDA akışı (alarm botu şablonu)
- [`examples/fund_reports_and_info.py`](examples/fund_reports_and_info.py) — fon keşfi, genel bilgiler, portföy dağılım raporu ve PDF indirme

## 📖 Kullanım Senaryoları

### Alarm Botu: Tüm BIST Piyasası Canlı Akışı

```python
from datetime import date, timedelta
from kap_client import DisclosureClass, Kap

today = date.today()
yesterday = today - timedelta(days=1)

with Kap() as kap:
    oda_list = kap.fetch_disclosures(
        None,
        yesterday,
        today,
        disclosure_class=DisclosureClass.ODA,
    )
    for d in oda_list:
        print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {d.stock_codes}: {d.subject}")
```

### Çok Yıllı Şirket ve Fon Sorguları (Otomatik Parçalama)

Artık manuel yıl döngüsü yazmanıza gerek yoktur:
- `fetch_disclosures()` yıl sınırlarını otomatik böler.
- `fetch_fund_disclosures()` hem yıl sınırlarını hem de 90 günlük pencereleri otomatik böler, `index` alanına göre tekilleştirir ve en yeniden eskiye sıralar.

```python
from kap_client import FundGroup, FundSubject, Kap

with Kap() as kap:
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

### Fon Genel Bilgileri ve Sunucu Taraflı Filtre

```python
from kap_client import FundGroup, FundSubject, Kap

with Kap() as kap:
    funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
    fund = next(f for f in funds if f.code == "AFA")

    if fund.permalink:
        info = kap.fetch_fund_general_info(fund.permalink)
        print(list(info.keys())[:5])

    # fund_oids ile sunucu taraflı filtre
    reports = kap.fetch_fund_disclosures(
        "2024-01-01",
        "2024-03-31",
        fund_group=FundGroup.YATIRIM_FONLARI,
        fund_oids=[fund.oid],
        subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
    )
```

### Ek Dosyaları İndirme (PDF / XLSX)

```python
from pathlib import Path
from kap_client import Kap

with Kap() as kap:
    disclosures = kap.fetch_disclosures("THYAO", "2024-01-01", "2024-03-31")
    disc = disclosures[0]

    if disc.has_attachment:
        for att in kap.fetch_attachments(disc.index):
            content = kap.download_attachment(att)
            Path(att.filename or f"{disc.index}.pdf").write_bytes(content)
```

### Arka Plan Servisleri & Rate-Limit Kontrolü

Kendi kuyruğunu ve hız limitini (token bucket) yöneten uygulamalarda iç 429 beklemesini kapatabilirsiniz:

```python
from kap_client import Kap, RateLimitError

def acquire_slot() -> None:
    ...

with Kap(
    timeout=20.0,
    max_retries=1,
    sleep_on_rate_limit=False,
    before_request=acquire_slot,
    jitter=(0.0, 0.0),
) as kap:
    try:
        rows = kap.fetch_disclosures(None, "2024-03-01", "2024-03-02")
    except RateLimitError as exc:
        print(f"{exc.retry_after} sn sonra tekrar dene")
```

### Hata Yönetimi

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
    print(f"Hisse kodu bulunamadı: {e.ticker}")
except EmptyResponseError:
    print("Seçilen aralıkta bildirim yok")
except RateLimitError as e:
    print(f"Hız limiti aşıldı. {e.retry_after} sn sonra tekrar deneyin")
except KapError as e:
    print(f"KAP hatası: {e}")
```

## 📚 API Özeti

| Metot | Açıklama |
|-------|----------|
| `fetch_companies(*, refresh=False)` | Tüm KAP kayıtlı şirketleri (oturum içi önbellekli) |
| `find_company(ticker, *, refresh=False)` | Büyük/küçük harf duyarsız hisse kodu → `Company` |
| `fetch_funds(fund_group, *, include_liquidated=False, refresh=False)` | Aktif (ve isteğe bağlı tasfiye edilmiş) fon listesi |
| `fetch_fund_members(fund_group, *, refresh=False)` | Fon grubuna ait portföy yönetim şirketleri |
| `fetch_fund_general_info(permalink)` | KAP fon bilgi sayfasındaki genel bilgiler (Next.js RSC `$xx` referansları çözümlenir) |
| `fetch_fund_summary(permalink) -> FundSummary` | Fonun sabit güncel resmi belgeleri (`IZAHNAME`, `BILGI_FORMU`, `ICTUZUK`, …) |
| `fetch_disclosures(company, start_date, end_date, *, subject_oids=None, disclosure_class=None)` | Tek şirket, şirket listesi veya tüm BIST (`None`) bildirimleri (otomatik yıl bölmeli) |
| `fetch_fund_disclosures(start_date, end_date, *, fund_code=None, fund_group=None, fund_oids=None, subject_oids=None, disclosure_class=None)` | Fon bildirimleri (otomatik yıl + 90 gün bölmeli) |
| `fetch_fund_disclosures_by_filter(fund_oid, subject_oid, days=365)` | Tek fon için tarih sınırı olmayan GET uç noktası |
| `fetch_disclosure_detail(disclosure, *, as_text=False, use_export=False)` | Bildirim HTML veya temizlenmiş düz metin çıktısı (`use_export=True` menüsüz temiz export HTML kullanır) |
| `fetch_disclosure_tables(disclosure) -> list[list[list[str]]]` | Temiz export HTML'inden yapısal tablolar (TGO/TER ve komisyon bildirimleri için ideal) |
| `fetch_expected_fund_disclosures(*, fund_group=None, fund_oids=None, member_oids=None)` | Beklenen fon bildirimi takvimi |
| `fetch_expected_company_disclosures(company=None, *, start_date=None, end_date=None)` | Beklenen BIST şirket bildirimi takvimi |
| `fetch_live_disclosures()` | Hafif tüm piyasa canlı KAP bildirim akışı |
| `fetch_attachments(disclosure_index)` | Bildirim eklerinin dosya adı ve indirme URL listesi |
| `download_attachment(attachment)` | Ek dosyayı `bytes` olarak indirir |
| `download_annual_archive(oid, year)` | Bir kurum/fonun yıllık bildirim metinleri ZIP arşivini indirir |

### Başlıca Enumlar

- **`DisclosureClass`**: `ODA`, `FR`, `DG`, `DUY`, `DKB`
- **`FundGroup`**: `BYF`, `YF`, `EYF`, `OKS`, `YYF`, `VFF`, `KFF`, `GMF`, `GSF`, `PFF`, `TEYF`
- **`FundSubject`**: 30'dan fazla fon bildirimi konu OID'si

## 🔗 Ekosistem

- **[tefas-client](https://github.com/semudu/tefas-client)** — TEFAS ve BEFAS yatırım fonu fiyatları, büyüklükleri ve portföy dağılımları için Python istemcisi
- **[fon-mcp](https://github.com/semudu/fon-mcp)** — `tefas-client` ve `kap-client` üzerine kurulu LLM/MCP fon araştırma sunucusu

## 🛠️ Geliştirme

```bash
git clone https://github.com/semudu/kap-client.git
cd kap-client
pip install -e ".[dev]"
ruff check src tests examples
ruff format --check src tests examples
mypy src
pytest -v
```

Katkı kuralları için [CONTRIBUTING.md](CONTRIBUTING.md) dosyasına bakabilirsiniz.

## Lisans

MIT
