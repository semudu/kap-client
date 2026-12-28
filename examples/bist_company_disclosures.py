"""BIST şirket bildirimlerini (ÖDA ve finansal rapor) çekme ve detay metni okuma örneği."""

from __future__ import annotations

from kap_client import DisclosureClass, Kap


def main() -> None:
    with Kap() as kap:
        # Birden fazla BIST şirketini tek sorguda çek
        disclosures = kap.fetch_disclosures(
            ["THYAO", "EREGL"],
            start_date="2024-01-01",
            end_date="2024-03-31",
            disclosure_class=DisclosureClass.FR,
        )
        print(f"Bulunan finansal rapor sayısı: {len(disclosures)}")

        for d in disclosures[:5]:
            print(f"[{d.publish_datetime:%Y-%m-%d %H:%M}] {d.stock_codes} | {d.subject}")
            print(f"  {d.url}")

        # İlk bildirimin detay sayfasını düz metin olarak oku
        if disclosures:
            text = kap.fetch_disclosure_detail(disclosures[0], as_text=True)
            print("\n--- İlk Bildirim Metni (ilk 400 karakter) ---")
            print(text[:400])


if __name__ == "__main__":
    main()
