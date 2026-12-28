"""Yatırım fonu raporları, genel bilgiler ve PDF ek indirme örneği."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from kap_client import FundGroup, FundSubject, Kap


def main() -> None:
    today = date.today()
    start = today - timedelta(days=120)

    with Kap() as kap:
        funds = kap.fetch_funds(FundGroup.YATIRIM_FONLARI)
        fund = next(f for f in funds if f.code == "AFA")
        print(f"Fon: {fund.code} — {fund.title} (OID: {fund.oid})")

        # Genel bilgiler (permalink mevcutsa)
        if fund.permalink:
            info = kap.fetch_fund_general_info(fund.permalink)
            print(f"Alınan genel bilgi alanı sayısı: {len(info)}")

        # 90 günü aşan aralıklar otomatik olarak parçalanıp birleştirilir
        reports = kap.fetch_fund_disclosures(
            start_date=start,
            end_date=today,
            fund_group=FundGroup.YATIRIM_FONLARI,
            fund_oids=[fund.oid],
            subject_oids=[FundSubject.PORTFOY_DAGILIM_RAPORU.value],
        )
        print(f"Bulunan Portföy Dağılım Raporu sayısı: {len(reports)}")

        if reports and reports[0].has_attachment:
            attachments = kap.fetch_attachments(reports[0].index)
            for att in attachments:
                data = kap.download_attachment(att)
                out_path = Path(att.filename or f"{reports[0].index}.pdf")
                out_path.write_bytes(data)
                print(f"İndirildi: {out_path} ({len(data):,} byte)")


if __name__ == "__main__":
    main()
