"""
Lekki parser XML polskich e-Sprawozdań Finansowych (e-KRS / Ministerstwo Finansów).
Wykorzystuje wbudowany moduł `xml.etree.ElementTree` (niskie zużycie RAM na mikrus-frog).
Obsługuje warianty: JednostkaInna, JednostkaMala, JednostkaMikro (RZiSPor / RZiSKalk / Bilans).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_text(root: ET.Element, target_tag: str) -> str | None:
    for el in root.iter():
        if _strip_ns(el.tag) == target_tag and el.text:
            return el.text.strip()
    return None


def _to_float(val: str | None) -> float | None:
    if not val:
        return None
    cleaned = val.strip().replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_kwoty(parent: ET.Element | None, tag_name: str) -> tuple[float | None, float | None]:
    """Zwraca parę (KwotaA - rok bieżący, KwotaB - rok poprzedni) dla podanego węzła."""
    if parent is None:
        return None, None
    for el in parent.iter():
        if _strip_ns(el.tag) == tag_name:
            kw_a = None
            kw_b = None
            for child in el:
                cname = _strip_ns(child.tag)
                if cname == "KwotaA":
                    kw_a = _to_float(child.text)
                elif cname == "KwotaB":
                    kw_b = _to_float(child.text)
            if kw_a is not None or kw_b is not None:
                return kw_a, kw_b
    return None, None


def _find_section(root: ET.Element, names: tuple[str, ...]) -> ET.Element | None:
    for el in root.iter():
        if _strip_ns(el.tag) in names:
            return el
    return None


def parse_ekrs_xml(xml_bytes: bytes) -> list[dict[str, Any]]:
    """
    Parsuje plik XML e-Sprawozdania Finansowego i zwraca listę rekordów
    (rok bieżący oraz rok poprzedni, jeśli obecny w KwotaB).
    """
    root = ET.fromstring(xml_bytes)

    period_start = _find_text(root, "OkresOd") or _find_text(root, "DataOd")
    period_end = _find_text(root, "OkresDo") or _find_text(root, "DataDo")
    if not period_end or len(period_end) < 4 or not period_end[:4].isdigit():
        raise ValueError("Nie rozpoznano daty końca okresu (OkresDo) w pliku XML.")

    fiscal_year = int(period_end[:4])
    currency = _find_text(root, "KodWaluty") or "PLN"

    bilans = _find_section(root, ("Bilans",))
    rzis = _find_section(root, ("RZiS", "RZiSPor", "RZiSKalk", "RachunekZyskowIStrat"))

    # Bilans: Aktywa, Kapitał własny (Pasywa_A), Zobowiązania (Pasywa_B), Środki pieniężne
    assets_a, assets_b = _extract_kwoty(bilans, "Aktywa")
    equity_a, equity_b = _extract_kwoty(bilans, "Pasywa_A")
    liab_a, liab_b = _extract_kwoty(bilans, "Pasywa_B")
    cash_a, cash_b = _extract_kwoty(bilans, "Aktywa_B_III_1_c")

    # RZiS: Przychody (A), Koszty (B), EBIT (F lub G), Zysk netto (L lub O)
    rev_a, rev_b = _extract_kwoty(rzis, "A")
    costs_a, costs_b = _extract_kwoty(rzis, "B")
    ebit_a, ebit_b = _extract_kwoty(rzis, "F")
    if ebit_a is None:
        ebit_a, ebit_b = _extract_kwoty(rzis, "G")
    net_a, net_b = _extract_kwoty(rzis, "L")
    if net_a is None:
        net_a, net_b = _extract_kwoty(rzis, "O")
    if net_a is None:
        net_a, net_b = _extract_kwoty(rzis, "I")

    records: list[dict[str, Any]] = [
        {
            "fiscal_year": fiscal_year,
            "period_start": period_start,
            "period_end": period_end,
            "currency": currency[:3],
            "revenue": rev_a,
            "operating_costs": costs_a,
            "operating_profit": ebit_a,
            "net_profit": net_a,
            "total_assets": assets_a,
            "equity": equity_a,
            "liabilities": liab_a,
            "cash_and_equivalents": cash_a,
        }
    ]

    if any(v is not None for v in (rev_b, net_b, assets_b, equity_b)):
        prev_year = fiscal_year - 1
        records.append(
            {
                "fiscal_year": prev_year,
                "period_start": f"{prev_year}-01-01",
                "period_end": f"{prev_year}-12-31",
                "currency": currency[:3],
                "revenue": rev_b,
                "operating_costs": costs_b,
                "operating_profit": ebit_b,
                "net_profit": net_b,
                "total_assets": assets_b,
                "equity": equity_b,
                "liabilities": liab_b,
                "cash_and_equivalents": cash_b,
            }
        )

    return records
