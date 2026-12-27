"""
Lekki, asynchroniczny klient Open API KRS oraz Białej Listy VAT.
Przeznaczony do pracy w FastAPI na serwerze o małej ilości RAM (mikrus-frog).
Wymaga: pip install httpx
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any, Literal

import httpx

KRS_BASE_URL = "https://api-krs.ms.gov.pl/api/krs"
WL_BASE_URL = "https://wl-api.mf.gov.pl/api"

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
DEFAULT_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "rotten-portal/1.0 (self-hosted)",
}


def normalize_krs(krs: str) -> str:
    """Czyści numer KRS i dopełnia zerami do 10 znaków."""
    digits = re.sub(r"\D", "", krs or "")
    if not digits or len(digits) > 10:
        raise ValueError(f"Nieprawidłowy numer KRS: {krs!r}")
    return digits.zfill(10)


def normalize_nip(nip: str) -> str:
    """Czyści numer NIP do 10 cyfr."""
    digits = re.sub(r"\D", "", nip or "")
    if len(digits) != 10:
        raise ValueError(f"Nieprawidłowy numer NIP: {nip!r}")
    return digits


def make_person_dedup_key(
    first_name: str,
    last_name: str,
    pesel_fragment: str | None = None,
) -> str:
    """
    Tworzy znormalizowany klucz deduplikacji osoby dla tabeli `persons`.
    Jeśli dostępny jest fragment PESEL, dołącza go do klucza.
    """
    fn = (first_name or "").strip().lower()
    ln = (last_name or "").strip().lower()
    pf = re.sub(r"\s+", "", (pesel_fragment or "").strip())
    raw = f"{fn}|{ln}|{pf}" if pf else f"{fn}|{ln}"
    # Skrócony hash zabezpiecza długość klucza przy bardzo długich nazwiskach
    if len(raw) > 180:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64]
    return raw


class KRSClient:
    """Asynchroniczny klient Open API KRS i Białej Listy VAT."""

    def __init__(self, timeout: httpx.Timeout = DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout

    async def fetch_krs_odpis(
        self,
        krs: str,
        odpis_type: Literal["OdpisAktualny", "OdpisPelny"] = "OdpisAktualny",
        rejestr: Literal["P", "S"] = "P",
    ) -> dict[str, Any]:
        """
        Pobiera OdpisAktualny lub OdpisPelny z Open API KRS.
        rejestr: 'P' = rejestr przedsiębiorców, 'S' = stowarzyszenia/fundacje.
        """
        krs_num = normalize_krs(krs)
        url = f"{KRS_BASE_URL}/{odpis_type}/{krs_num}"
        params = {"rejestr": rejestr, "format": "json"}

        async with httpx.AsyncClient(
            timeout=self._timeout,
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
        ) as client:
            resp = await client.get(url, params=params)
            if resp.status_code == 404:
                raise LookupError(f"Podmiot KRS {krs_num} nie istnieje w rejestrze '{rejestr}'.")
            resp.raise_for_status()
            return resp.json()

    async def fetch_white_list_by_nip(
        self,
        nip: str,
        check_date: str | None = None,
    ) -> dict[str, Any] | None:
        """
        Pobiera status VAT i rachunki bankowe z Białej Listy MF po numerze NIP.
        check_date: format YYYY-MM-DD (domyślnie dzisiejsza data).
        """
        nip_num = normalize_nip(nip)
        query_date = check_date or date.today().isoformat()
        url = f"{WL_BASE_URL}/search/nip/{nip_num}"
        params = {"date": query_date}

        async with httpx.AsyncClient(
            timeout=self._timeout,
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
        ) as client:
            resp = await client.get(url, params=params)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            data = resp.json()
            return data.get("result", {}).get("subject")

    async def fetch_company_bundle(
        self,
        krs: str,
        include_full_history: bool = True,
        rejestr: Literal["P", "S"] = "P",
    ) -> dict[str, Any]:
        """
        Pobiera komplet danych dla spółki: OdpisAktualny, opcjonalnie OdpisPelny
        (historia zarządu/wspólników) oraz automatycznie dopytuje Białą Listę VAT (jeśli w KRS jest NIP).
        """
        aktualny = await self.fetch_krs_odpis(krs, "OdpisAktualny", rejestr=rejestr)
        parsed = parse_odpis_aktualny(aktualny)

        pelny = None
        historical_relations: list[dict[str, Any]] = []
        if include_full_history:
            try:
                pelny = await self.fetch_krs_odpis(krs, "OdpisPelny", rejestr=rejestr)
                active_keys = {
                    (p["dedup_key"], p["role_type"])
                    for p in parsed["persons_and_relations"]
                }
                historical_relations = parse_odpis_pelny_history(pelny, active_keys)
            except Exception:
                pelny = None

        vat_subject = None
        nip = parsed["company"].get("nip")
        if nip:
            try:
                vat_subject = await self.fetch_white_list_by_nip(nip)
            except Exception:
                # Biała Lista nie powinna blokować zapisu danych z KRS
                vat_subject = None

        if vat_subject:
            parsed["company"]["vat_status"] = vat_subject.get("statusVat")
            parsed["company"]["bank_accounts"] = vat_subject.get("accountNumbers", [])

        return {
            "company": parsed["company"],
            "persons_and_relations": parsed["persons_and_relations"],
            "historical_relations": historical_relations,
            "related_companies": parsed["related_companies"],
            "raw_aktualny": aktualny,
            "raw_pelny": pelny,
            "vat_subject": vat_subject,
        }


def parse_odpis_aktualny(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Wyciąga z surowego JSON-a OdpisAktualny płaskie struktury gotowe do zapisu
    w tabelach `companies`, `persons` oraz `relations`.
    """
    odpis = payload.get("odpis", {})
    naglowek = odpis.get("naglowekA", {})
    dane = odpis.get("dane", {})
    dzial1 = dane.get("dzial1", {})
    dzial2 = dane.get("dzial2", {})
    dzial3 = dane.get("dzial3", {})

    podmiot = dzial1.get("danePodmiotu", {})
    identyfikatory = podmiot.get("identyfikatory", {})
    siedziba = dzial1.get("siedzibaIAdres", {})
    adres = siedziba.get("adres", {})

    # Kody PKD
    pkd_section = dzial3.get("przedmiotDzialalnosci", {})
    main_pkd_list = pkd_section.get("przedmiotPrzewazajacejDzialalnosci", [])
    other_pkd_list = pkd_section.get("przedmiotPozostalejDzialalnosci", [])

    def _fmt_pkd(item: dict[str, Any]) -> dict[str, Any]:
        code = ".".join(
            part for part in [item.get("kodDzial"), item.get("kodKlasa"), item.get("kodPodklasa")] if part
        )
        return {"code": code, "description": item.get("opis")}

    all_pkd = [_fmt_pkd(x) for x in main_pkd_list + other_pkd_list]
    main_pkd_code = _fmt_pkd(main_pkd_list[0])["code"] if main_pkd_list else None

    # Kapitał zakładowy
    kapital_raw = dzial1.get("kapital", {}).get("wysokoscKapitaluZakladowego", {})
    share_capital = None
    if kapital_raw.get("wartosc"):
        val_str = str(kapital_raw["wartosc"]).replace(" ", "").replace(",", ".")
        try:
            share_capital = float(val_str)
        except ValueError:
            share_capital = None

    company = {
        "krs": naglowek.get("numerKRS"),
        "nip": identyfikatory.get("nip"),
        "regon": identyfikatory.get("regon"),
        "name": podmiot.get("nazwa"),
        "legal_form": podmiot.get("formaPrawna"),
        "status": "WYKRESLONY" if naglowek.get("stanPozycji") == 2 else "AKTYWNY",
        "registration_date": naglowek.get("dataRejestracjiWKRS"),
        "share_capital": share_capital,
        "currency": kapital_raw.get("waluta") or "PLN",
        "main_pkd": main_pkd_code,
        "pkd_list": all_pkd,
        "address_street": " ".join(
            p for p in [adres.get("ulica"), adres.get("nrDomu"), adres.get("nrLokalu")] if p
        ).strip()
        or None,
        "address_city": adres.get("miejscowosc") or siedziba.get("siedziba", {}).get("miejscowosc"),
        "address_postal": adres.get("kodPocztowy"),
        "address_country": adres.get("kraj") or "POLSKA",
        "vat_status": None,
        "bank_accounts": [],
    }

    # Osoby i relacje: Zarząd, Rada Nadzorcza, Prokurenci, Wspólnicy
    persons_and_relations: list[dict[str, Any]] = []

    def _extract_person(person_obj: dict[str, Any], role_type: str, role_label: str | None) -> None:
        imiona = person_obj.get("imiona", {})
        nazwisko = person_obj.get("nazwisko", {})
        first_name = imiona.get("imie") or ""
        second_name = imiona.get("imieDrugie")
        last_name = nazwisko.get("nazwiskoICzlon") or ""
        if nazwisko.get("nazwiskoIICzlon"):
            last_name = f"{last_name}-{nazwisko['nazwiskoIICzlon']}"
        if not first_name and not last_name:
            return
        pesel = person_obj.get("identyfikator", {}).get("pesel")
        persons_and_relations.append(
            {
                "dedup_key": make_person_dedup_key(first_name, last_name, pesel),
                "first_name": first_name.strip(),
                "second_name": second_name.strip() if second_name else None,
                "last_name": last_name.strip(),
                "pesel_fragment": pesel,
                "role_type": role_type,
                "role_label": role_label,
                "source": "KRS_AKTUALNY",
            }
        )

    # 1. Zarząd (reprezentacja)
    for member in dzial2.get("reprezentacja", {}).get("sklad", []):
        _extract_person(member, "ZARZAD", member.get("funkcjaWOrganie"))

    # 2. Rada nadzorcza
    for organ in dzial2.get("organNadzoru", []) or []:
        for member in organ.get("sklad", []):
            _extract_person(member, "RADA_NADZORCZA", member.get("funkcjaWOrganie"))

    # 3. Prokurenci
    for prok in dzial2.get("prokura", []) or []:
        _extract_person(prok, "PROKURENT", prok.get("rodzajProkury"))

    # 4. Wspólnicy (osoby fizyczne oraz spółki-wspólnicy z KRS)
    related_companies: list[dict[str, Any]] = []
    for wsp in dzial1.get("wspolnicySpzoo", []) or []:
        if wsp.get("imiona") or wsp.get("nazwisko"):
            _extract_person(wsp, "WSPOLNIK", wsp.get("posiadaneUdzialy"))
        elif wsp.get("nazwa"):
            rel_ident = wsp.get("identyfikatory", {}) or {}
            raw_rel_krs = rel_ident.get("krs") or wsp.get("krs") or wsp.get("nrKRS")
            if raw_rel_krs:
                try:
                    rel_krs = normalize_krs(str(raw_rel_krs))
                    related_companies.append(
                        {
                            "krs": rel_krs,
                            "name": wsp.get("nazwa"),
                            "role_type": "WSPOLNIK",
                            "role_label": wsp.get("posiadaneUdzialy") or "WSPÓLNIK (SPÓŁKA)",
                        }
                    )
                except ValueError:
                    pass

    return {
        "company": company,
        "persons_and_relations": persons_and_relations,
        "related_companies": related_companies,
    }


def _collect_persons_from_list(
    items: list[dict[str, Any]],
    role_type: str,
    label_key: str,
    out: list[dict[str, Any]],
) -> None:
    for item in items or []:
        if not isinstance(item, dict):
            continue
        imiona = item.get("imiona", {})
        nazwisko = item.get("nazwisko", {})
        if not isinstance(imiona, dict) or not isinstance(nazwisko, dict):
            continue
        first_name = imiona.get("imie") or ""
        second_name = imiona.get("imieDrugie")
        last_name = nazwisko.get("nazwiskoICzlon") or ""
        if nazwisko.get("nazwiskoIICzlon"):
            last_name = f"{last_name}-{nazwisko['nazwiskoIICzlon']}"
        if not first_name and not last_name:
            continue
        pesel = (item.get("identyfikator") or {}).get("pesel")
        out.append(
            {
                "dedup_key": make_person_dedup_key(first_name, last_name, pesel),
                "first_name": first_name.strip(),
                "second_name": second_name.strip() if second_name else None,
                "last_name": last_name.strip(),
                "pesel_fragment": pesel,
                "role_type": role_type,
                "role_label": item.get(label_key),
                "source": "KRS_PELNY",
            }
        )


def parse_odpis_pelny_history(
    payload: dict[str, Any],
    active_keys: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    """
    Wyciąga z OdpisPelny historyczne osoby (nieobecne w aktualnym odpisie)
    z zarządu, rady nadzorczej, prokury oraz wspólników.
    """
    odpis = payload.get("odpis", {})
    dane = odpis.get("dane", {})
    dzial1 = dane.get("dzial1", {})
    dzial2 = dane.get("dzial2", {})

    candidates: list[dict[str, Any]] = []

    rep = dzial2.get("reprezentacja")
    if isinstance(rep, list):
        for r in rep:
            _collect_persons_from_list(r.get("sklad", []), "ZARZAD", "funkcjaWOrganie", candidates)
    elif isinstance(rep, dict):
        _collect_persons_from_list(rep.get("sklad", []), "ZARZAD", "funkcjaWOrganie", candidates)

    for organ in dzial2.get("organNadzoru", []) or []:
        _collect_persons_from_list(organ.get("sklad", []), "RADA_NADZORCZA", "funkcjaWOrganie", candidates)

    _collect_persons_from_list(dzial2.get("prokura", []) or [], "PROKURENT", "rodzajProkury", candidates)
    _collect_persons_from_list(dzial1.get("wspolnicySpzoo", []) or [], "WSPOLNIK", "posiadaneUdzialy", candidates)

    seen: set[tuple[str, str]] = set()
    historical: list[dict[str, Any]] = []
    for item in candidates:
        key = (item["dedup_key"], item["role_type"])
        if key in active_keys or key in seen:
            continue
        seen.add(key)
        historical.append(item)
    return historical
