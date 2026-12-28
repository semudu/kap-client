"""Tests for kap-client v1.4.0 features (all HTTP mocked)."""

from __future__ import annotations

import json
import zipfile
from io import BytesIO

import pytest
from pytest_httpx import HTTPXMock

from kap_client import FundGroup, Kap
from kap_client._endpoints import (
    BATCH_NEWS_YEAR_URL,
    DISCLOSURE_EXPORT_EXCEL_URL,
    DISCLOSURE_LIVE_URL,
    EXPECTED_COMPANY_DISCLOSURES_URL,
    EXPECTED_FUND_DISCLOSURES_URL,
    FILE_DOWNLOAD_URL,
    FUND_GENERAL_INFO_URL,
    FUND_SUMMARY_URL,
)


def _wrap_next_f(chunk: str) -> str:
    return f"<script>self.__next_f.push([1,{json.dumps(chunk)}])</script>"


def test_fetch_fund_general_info_resolves_rsc_utf8_chunks(httpx_mock: HTTPXMock) -> None:
    slug = "mac-test-fund"
    strategy = "Fon toplam değerinin en az %80'i yerli ortaklık paylarına yatırılır — ğüşıöçİ."
    byte_len = len(strategy.encode("utf-8"))
    chunk_payload = (
        "ödenir."
        f"3f:T{byte_len:x},{strategy}\n"
        '1a:{"itemName":"Fonun Yatırım Amacı veya Stratejisi","itemKey":"k1",'
        '"value":[{"fonunYatirimAmaci":"$3f","riskDegeri":"6"}]}\n'
        '1b:{"itemName":"Diğer Hususlar","itemKey":"k2","value":"$99"}\n'
    )
    html = f"<html><body>{_wrap_next_f(chunk_payload)}</body></html>"
    httpx_mock.add_response(method="GET", url=f"{FUND_GENERAL_INFO_URL}/{slug}", text=html)

    with Kap(jitter=(0.0, 0.0)) as kap:
        info = kap.fetch_fund_general_info(slug)

    assert info["Fonun Yatırım Amacı veya Stratejisi"]["value"][0]["fonunYatirimAmaci"] == strategy
    assert info["Fonun Yatırım Amacı veya Stratejisi"]["value"][0]["riskDegeri"] == "6"
    # Unknown reference stays intact
    assert info["Diğer Hususlar"]["value"] == "$99"


def test_fetch_fund_summary_parses_pinned_documents(httpx_mock: HTTPXMock) -> None:
    slug = "aft-test-fund"
    payload = (
        '{"fundObj":{"objId":"33E5FED7E77300EAE0530A4A622B2AEA","fundType":"SYF",'
        '"fundName":"AK PORTFÖY YENİ TEKNOLOJİLER","mkkMemberOid":"founder123",'
        '"title":"AK PORTFÖY YÖNETİMİ A.Ş.","fundCode":"AFT","fundState":"Y"},'
        '"fundDocuments":{'
        '"IZAHNAME":[{"fileOid":"oid_izh","disclosureIndex":1560160,"fileName":"AFT_IZH.pdf","extension":"pdf"}],'
        '"BILGI_FORMU":[{"fileOid":"oid_ybf","disclosureIndex":1671391,"fileName":"AFT_YBF.pdf","extension":"pdf"}],'
        '"ICTUZUK":[{"fileOid":"oid_ict","disclosureIndex":492638,"fileName":"ICT.pdf","extension":"pdf"}],'
        '"TANITIM_FORMU":[]}}'
    )
    html = f"<html><body>{_wrap_next_f(payload)}</body></html>"
    httpx_mock.add_response(method="GET", url=f"{FUND_SUMMARY_URL}/{slug}", text=html)

    with Kap(jitter=(0.0, 0.0)) as kap:
        summary = kap.fetch_fund_summary(slug)

    assert summary.oid == "33E5FED7E77300EAE0530A4A622B2AEA"
    assert summary.fund_code == "AFT"
    assert summary.fund_name == "AK PORTFÖY YENİ TEKNOLOJİLER"
    assert summary.founder_oid == "founder123"
    assert summary.is_active is True
    ybf = summary.latest_document("bilgi_formu")
    assert ybf is not None
    assert ybf.filename == "AFT_YBF.pdf"
    assert ybf.url == f"{FILE_DOWNLOAD_URL}/oid_ybf"
    assert summary.latest_document("TANITIM_FORMU") is None


def test_fetch_disclosure_tables_and_export_text_nested_layout(httpx_mock: HTTPXMock) -> None:
    export_html = """
    <html><head><title>Export</title><style>body{color:black}</style></head>
    <body>
      <table>
        <tr>
          <td><table><tr><td><div>Yıllık Azami Fon Toplam Gider Oranı (%)</div></td><td></td></tr></table></td>
          <td><div>% 2</div></td>
        </tr>
        <tr>
          <td><table><tr><td><div>Dönem Sonu İtibariyle Gerçekleşen Fon Toplam Gider Oranı (%)</div></td><td></td></tr></table></td>
          <td><div>% 1,08</div></td>
        </tr>
      </table>
      <table>
        <tr><th>Aracı Kurum</th><th>Komisyon (TL)</th><th>Oran (%)</th></tr>
        <tr><td>Ak Yatırım A.Ş.</td><td>500.093,19</td><td>% 0,021</td></tr>
        <tr><td>Ata Yatırım A.Ş.</td><td>189.524,66</td><td>% 0,02</td></tr>
      </table>
    </body></html>
    """
    httpx_mock.add_response(
        method="GET", url=f"{DISCLOSURE_EXPORT_EXCEL_URL}/1677624", text=export_html
    )
    httpx_mock.add_response(
        method="GET", url=f"{DISCLOSURE_EXPORT_EXCEL_URL}/1677624", text=export_html
    )

    with Kap(jitter=(0.0, 0.0)) as kap:
        tables = kap.fetch_disclosure_tables(1677624)
        text = kap.fetch_disclosure_detail(
            "https://www.kap.org.tr/tr/Bildirim/1677624",
            as_text=True,
            use_export=True,
        )

    assert len(tables) == 2
    assert tables[0][0] == ["Yıllık Azami Fon Toplam Gider Oranı (%)", "% 2"]
    assert tables[0][1] == [
        "Dönem Sonu İtibariyle Gerçekleşen Fon Toplam Gider Oranı (%)",
        "% 1,08",
    ]
    assert tables[1][1] == ["Ak Yatırım A.Ş.", "500.093,19", "% 0,021"]
    assert "Dönem Sonu İtibariyle Gerçekleşen Fon Toplam Gider Oranı (%) | % 1,08" in text
    assert "Export" not in text
    assert "color:black" not in text


def test_fetch_expected_fund_and_company_disclosures(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="POST",
        url=EXPECTED_FUND_DISCLOSURES_URL,
        json=[
            {
                "startDate": "01.01.2027",
                "endDate": "11.01.2027",
                "fundCode": "AFT",
                "fundName": "AK PORTFÖY YENİ TEKNOLOJİLER",
                "ruleType": "12. Ay",
                "subject": "Portföy Dağılım Raporu",
                "year": 2026,
            }
        ],
    )
    httpx_mock.add_response(
        method="POST",
        url=EXPECTED_COMPANY_DISCLOSURES_URL,
        json=[
            {
                "startDate": "01.02.2027",
                "endDate": "01.03.2027",
                "companyTitle": "TÜRK HAVA YOLLARI A.O.",
                "stockCode": "THYAO",
                "ruleType": "Yıllık",
                "subject": "Finansal Rapor",
                "year": 2026,
            }
        ],
    )

    with Kap(jitter=(0.0, 0.0)) as kap:
        fund_sched = kap.fetch_expected_fund_disclosures(
            fund_group=FundGroup.YATIRIM_FONLARI, fund_oids=["oid_aft"]
        )
        comp_sched = kap.fetch_expected_company_disclosures(
            company="4028e4a140f2ed710140f36a7a880025",
            start_date="2027-01-01",
            end_date="2027-03-31",
        )

    assert len(fund_sched) == 1
    assert fund_sched[0].fund_code == "AFT"
    assert fund_sched[0].end_date == "11.01.2027"
    assert len(comp_sched) == 1
    assert comp_sched[0].stock_code == "THYAO"
    assert comp_sched[0].subject == "Finansal Rapor"


def test_fetch_live_disclosures(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        method="GET",
        url=DISCLOSURE_LIVE_URL,
        json=[
            {
                "disclosureIndex": 1718277,
                "publishDate": "28.12.2026 20:03:44",
                "title": "TÜRK TELEKOMÜNİKASYON A.Ş.",
                "subject": "Payların Geri Alınmasına İlişkin Bildirim",
                "summary": "Pay Geri Alım İşlemleri",
            }
        ],
    )

    with Kap(jitter=(0.0, 0.0)) as kap:
        items = kap.fetch_live_disclosures()

    assert len(items) == 1
    assert items[0].index == 1718277
    assert items[0].title == "TÜRK TELEKOMÜNİKASYON A.Ş."
    assert items[0].url.endswith("/1718277")


def test_download_annual_archive(httpx_mock: HTTPXMock) -> None:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AFT-2026.doc", b"fake-doc")
    zip_bytes = buf.getvalue()
    httpx_mock.add_response(
        method="GET",
        url=f"{BATCH_NEWS_YEAR_URL}/oid_aft/2026",
        content=zip_bytes,
    )

    with Kap(jitter=(0.0, 0.0)) as kap:
        data = kap.download_annual_archive("oid_aft", 2026)
        with pytest.raises(ValueError, match="oid"):
            kap.download_annual_archive("  ", 2026)
        with pytest.raises(ValueError, match="year"):
            kap.download_annual_archive("oid_aft", 1999)

    assert data == zip_bytes
