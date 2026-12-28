"""Tüm BIST piyasası canlı bildirim akışı örneği (alarm botu şablonu)."""

from __future__ import annotations

from datetime import date, timedelta

from kap_client import DisclosureClass, Kap


def main() -> None:
    today = date.today()
    yesterday = today - timedelta(days=1)

    with Kap() as kap:
        # company=None -> tüm BIST piyasasındaki Özel Durum Açıklamaları (ÖDA)
        oda_feed = kap.fetch_disclosures(
            None,
            start_date=yesterday,
            end_date=today,
            disclosure_class=DisclosureClass.ODA,
        )
        print(f"Son 2 günde {len(oda_feed)} Özel Durum Açıklaması (ÖDA) yayınlandı:\n")

        for d in oda_feed[:15]:
            ticker = d.stock_codes or "-"
            print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {ticker:8s} | {d.subject}")
            if d.summary:
                print(f"   Özet: {d.summary[:120]}")


if __name__ == "__main__":
    main()
