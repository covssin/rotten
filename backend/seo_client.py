"""
Lekki, asynchroniczny moduł do podstawowego audytu widoczności strony WWW firmy.
Zoptymalizowany pod małą ilość RAM (mikrus-frog) – bez headless browsera.
Wymaga: pip install httpx beautifulsoup4
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

DEFAULT_TIMEOUT = httpx.Timeout(12.0, connect=5.0)
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; rotten-portal/1.0; +https://kmucha.pl)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.7",
}

SOCIAL_PATTERNS = {
    "linkedin": re.compile(r"https?://(?:www\.)?linkedin\.com/(?:company|in)/[^\s\"'<>?#]+", re.I),
    "facebook": re.compile(r"https?://(?:www\.|m\.)?facebook\.com/(?!sharer|share\.php|dialog)[^\s\"'<>?#]+", re.I),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/(?!p/|reel/|explore)[^\s\"'<>?#]+", re.I),
    "youtube": re.compile(r"https?://(?:www\.)?youtube\.com/(?:@|channel/|c/|user/)[^\s\"'<>?#]+", re.I),
    "x": re.compile(r"https?://(?:www\.)?(?:twitter\.com|x\.com)/(?!intent|share)[^\s\"'<>?#]+", re.I),
}

GA4_PATTERN = re.compile(r"\bG-[A-Z0-9]{6,12}\b")
GTM_PATTERN = re.compile(r"\bGTM-[A-Z0-9]{5,10}\b")


def normalize_url(url: str) -> str:
    """Dodaje https:// jeśli brakuje protokołu."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL nie może być pusty.")
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if not parsed.netloc:
        raise ValueError(f"Nieprawidłowy adres URL: {url!r}")
    return raw


def _contains_nip(text: str, nip: str | None) -> bool:
    """
    Sprawdza, czy 10-cyfrowy NIP pojawia się w tekście strony
    (ignoruje myślniki, spacje i opcjonalny prefiks PL).
    """
    if not nip:
        return False
    clean_nip = re.sub(r"\D", "", nip)
    if len(clean_nip) != 10:
        return False

    # Wariant dokładny po usunięciu separatorów z tekstu
    compact_text = re.sub(r"[\s\-]", "", text)
    return clean_nip in compact_text


def _extract_analytics(html: str) -> dict[str, Any]:
    """Wykrywa tagi GA4 oraz Google Tag Manager w surowym HTML."""
    ga4_ids = sorted(set(GA4_PATTERN.findall(html)))
    gtm_ids = sorted(set(GTM_PATTERN.findall(html)))
    has_gtag_script = "googletagmanager.com/gtag/js" in html or "googletagmanager.com/gtm.js" in html
    return {
        "has_ga_or_gtm": bool(ga4_ids or gtm_ids or has_gtag_script),
        "ga4_ids": ga4_ids,
        "gtm_ids": gtm_ids,
    }


def _extract_social_profiles(soup: BeautifulSoup, base_url: str) -> dict[str, list[str]]:
    """Wyciąga unikalne linki do profili społecznościowych z atrybutów href."""
    found: dict[str, set[str]] = {k: set() for k in SOCIAL_PATTERNS}
    for a_tag in soup.find_all("a", href=True):
        href = urljoin(base_url, a_tag["href"].strip())
        for platform, pattern in SOCIAL_PATTERNS.items():
            if pattern.match(href):
                found[platform].add(href.rstrip("/"))
    return {k: sorted(v) for k, v in found.items() if v}


class SEOClient:
    """Asynchroniczny, lekki skaner podstawowych sygnałów SEO i wiarygodności."""

    def __init__(self, timeout: httpx.Timeout = DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout

    async def check_website(
        self,
        url: str,
        expected_nip: str | None = None,
    ) -> dict[str, Any]:
        """
        Pobiera stronę główną i zwraca wynik zgodny z tabelą `seo_checks`.
        """
        target_url = normalize_url(url)

        async with httpx.AsyncClient(
            timeout=self._timeout,
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
        ) as client:
            resp = await client.get(target_url)

        final_url = str(resp.url)
        html = resp.text or ""
        soup = BeautifulSoup(html, "html.parser")

        # Title
        page_title = None
        if soup.title and soup.title.string:
            page_title = " ".join(soup.title.string.split())[:500]

        # Meta description
        meta_description = None
        meta_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
        if meta_tag and meta_tag.get("content"):
            meta_description = " ".join(str(meta_tag["content"]).split())

        # Widoczny tekst strony (bez skryptów i stylów) pod weryfikację NIP
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        visible_text = soup.get_text(" ", strip=True)

        has_nip = _contains_nip(visible_text, expected_nip) if expected_nip else None
        analytics = _extract_analytics(html)
        social_profiles = _extract_social_profiles(soup, final_url)

        return {
            "checked_url": final_url,
            "http_status": resp.status_code,
            "page_title": page_title,
            "meta_description": meta_description,
            "has_nip_on_site": has_nip,
            "has_ga_or_gtm": analytics["has_ga_or_gtm"],
            "ga4_ids": analytics["ga4_ids"],
            "gtm_ids": analytics["gtm_ids"],
            "social_profiles": social_profiles,
            "source_provider": "httpx",
        }
