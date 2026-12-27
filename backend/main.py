"""
Lekki backend FastAPI dla portalu Rejestry & Widoczność (rotten).
Przeznaczony na mały VPS (mikrus-frog) z zewnętrzną bazą MariaDB (covssin2).
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any

import aiomysql
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.db_bridge import HttpDBPool
from backend.financials_client import parse_ekrs_xml
from backend.krs_client import KRSClient, normalize_krs, normalize_nip
from backend.seo_client import SEOClient

load_dotenv()

# Globalna pula połączeń do MariaDB (mały rozmiar pod skromny VPS)
db_pool: Any = None
krs_client = KRSClient()
seo_client = SEOClient()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool
    bridge_url = os.getenv("DB_BRIDGE_URL", "").strip()
    bridge_token = os.getenv("DB_BRIDGE_TOKEN", "").strip()
    if bridge_url and bridge_token:
        db_pool = HttpDBPool(bridge_url, bridge_token)
    else:
        db_pool = await aiomysql.create_pool(
            host=os.getenv("DB_HOST", "127.0.0.1"),
            port=int(os.getenv("DB_PORT", "3306")),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", ""),
            db=os.getenv("DB_NAME", "rotten"),
            charset="utf8mb4",
            autocommit=True,
            minsize=1,
            maxsize=5,
            connect_timeout=5,
        )
    yield
    if db_pool is not None:
        db_pool.close()
        await db_pool.wait_closed()


app = FastAPI(
    title="Rotten API",
    version="0.1.0",
    lifespan=lifespan,
)

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "*").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _get_pool() -> Any:
    if db_pool is None:
        raise HTTPException(status_code=503, detail="Pula połączeń z bazą nie jest gotowa.")
    return db_pool


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Sprawdza status API oraz łączność z MariaDB na cyber_Folks."""
    try:
        pool = _get_pool()
        async with pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1")
                await cur.fetchone()
        return {"status": "ok", "database": "connected"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}") from exc


async def _upsert_company_bundle(bundle: dict[str, Any], fetch_related: bool = True) -> int:
    """Zapisuje lub aktualizuje spółkę, osoby, historię oraz spółki-wspólników w MariaDB."""
    c = bundle["company"]
    relations = bundle["persons_and_relations"]
    historical = bundle.get("historical_relations") or []
    related_companies = bundle.get("related_companies") or []
    raw_json = json.dumps(bundle["raw_aktualny"], ensure_ascii=False)
    pkd_json = json.dumps(c.get("pkd_list") or [], ensure_ascii=False)
    bank_json = json.dumps(c.get("bank_accounts") or [], ensure_ascii=False)

    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                INSERT INTO companies (
                    krs, nip, regon, name, legal_form, status, registration_date,
                    share_capital, currency, main_pkd, pkd_json,
                    address_street, address_city, address_postal, address_country,
                    vat_status, bank_accounts_json, raw_krs_json, last_krs_sync
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, NOW()
                )
                ON DUPLICATE KEY UPDATE
                    nip = VALUES(nip),
                    regon = VALUES(regon),
                    name = VALUES(name),
                    legal_form = VALUES(legal_form),
                    status = VALUES(status),
                    share_capital = VALUES(share_capital),
                    currency = VALUES(currency),
                    main_pkd = VALUES(main_pkd),
                    pkd_json = VALUES(pkd_json),
                    address_street = VALUES(address_street),
                    address_city = VALUES(address_city),
                    address_postal = VALUES(address_postal),
                    address_country = VALUES(address_country),
                    vat_status = COALESCE(VALUES(vat_status), vat_status),
                    bank_accounts_json = VALUES(bank_accounts_json),
                    raw_krs_json = VALUES(raw_krs_json),
                    last_krs_sync = NOW(),
                    id = LAST_INSERT_ID(id)
                """,
                (
                    c["krs"],
                    c.get("nip"),
                    c.get("regon"),
                    c.get("name") or f"KRS {c['krs']}",
                    c.get("legal_form"),
                    c.get("status") or "AKTYWNY",
                    c.get("registration_date"),
                    c.get("share_capital"),
                    c.get("currency") or "PLN",
                    c.get("main_pkd"),
                    pkd_json,
                    c.get("address_street"),
                    c.get("address_city"),
                    c.get("address_postal"),
                    c.get("address_country") or "POLSKA",
                    c.get("vat_status"),
                    bank_json,
                    raw_json,
                ),
            )
            company_id = int(cur.lastrowid)

            # Odśwież relacje (aktualne + historyczne) dla tej spółki
            await cur.execute(
                "DELETE FROM relations WHERE company_id = %s AND source IN ('KRS_AKTUALNY', 'KRS_PELNY')",
                (company_id,),
            )

            for item, is_active, src in [
                *[(x, 1, "KRS_AKTUALNY") for x in relations],
                *[(x, 0, "KRS_PELNY") for x in historical],
            ]:
                await cur.execute(
                    """
                    INSERT INTO persons (dedup_key, first_name, second_name, last_name, pesel_fragment)
                    VALUES (%s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        second_name = COALESCE(VALUES(second_name), second_name),
                        pesel_fragment = COALESCE(VALUES(pesel_fragment), pesel_fragment),
                        id = LAST_INSERT_ID(id)
                    """,
                    (
                        item["dedup_key"],
                        item["first_name"],
                        item.get("second_name"),
                        item["last_name"],
                        item.get("pesel_fragment"),
                    ),
                )
                person_id = int(cur.lastrowid)

                await cur.execute(
                    """
                    INSERT INTO relations (company_id, person_id, role_type, role_label, is_active, source)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        company_id,
                        person_id,
                        item["role_type"],
                        item.get("role_label"),
                        is_active,
                        src,
                    ),
                )

    # Automatyczne dociągnięcie spółek-wspólników (spółek-matek) poza głównym kursorem
    for rel in related_companies:
        rel_krs = rel["krs"]
        if rel_krs == c["krs"]:
            continue
        rel_company_id: int | None = None
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute("SELECT id FROM companies WHERE krs = %s", (rel_krs,))
                existing = await cur.fetchone()
                if existing:
                    rel_company_id = int(existing["id"])

        if rel_company_id is None and fetch_related:
            try:
                rel_bundle = await krs_client.fetch_company_bundle(rel_krs, include_full_history=False)
                rel_company_id = await _upsert_company_bundle(rel_bundle, fetch_related=False)
            except Exception:
                rel_company_id = None

        if rel_company_id is not None:
            async with pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    await cur.execute(
                        """
                        INSERT INTO relations (company_id, related_company_id, role_type, role_label, is_active, source)
                        VALUES (%s, %s, %s, %s, 1, 'KRS_AKTUALNY')
                        """,
                        (company_id, rel_company_id, rel["role_type"], rel.get("role_label")),
                    )

    return company_id


@app.get("/company/by-nip/{nip}")
async def get_company_by_nip(nip: str) -> dict[str, Any]:
    """Znajduje numer KRS na podstawie NIP (cache lub Biała Lista VAT MF) i zwraca pełny profil spółki."""
    try:
        nip_num = normalize_nip(nip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute("SELECT krs FROM companies WHERE nip = %s LIMIT 1", (nip_num,))
            row = await cur.fetchone()
            if row:
                return await get_company(row["krs"], refresh=False)

    try:
        subject = await krs_client.fetch_white_list_by_nip(nip_num)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Błąd zapytania Białej Listy MF: {exc}") from exc

    krs_val = subject.get("krs") if subject else None
    if not krs_val:
        raise HTTPException(
            status_code=404,
            detail=f"Nie znaleziono numeru KRS dla NIP {nip_num} (podmiot może być JDG lub nie figurować na Białej Liście).",
        )
    return await get_company(krs_val, refresh=False)


class BatchKRSRequest(BaseModel):
    krs_list: list[str]


@app.post("/companies/batch")
async def batch_import_companies(payload: BatchKRSRequest) -> dict[str, Any]:
    """Pobiera i zapisuje wiele numerów KRS naraz (maks. 15) do szybkiego budowania grafu grupy."""
    items = payload.krs_list[:15]
    loaded: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for raw_krs in items:
        try:
            comp = await get_company(raw_krs, refresh=False)
            loaded.append({"id": comp["id"], "krs": comp["krs"], "name": comp["name"]})
        except HTTPException as exc:
            errors.append({"krs": raw_krs, "error": str(exc.detail)})
        except Exception as exc:
            errors.append({"krs": raw_krs, "error": str(exc)})
    return {"loaded": loaded, "errors": errors}


@app.get("/company/{company_id}/alerts")
async def get_company_alerts(company_id: int) -> dict[str, Any]:
    """Wylicza automatyczne sygnały ryzyka (Red Flags) na podstawie danych KRS, Białej Listy i SEO."""
    pool = _get_pool()
    alerts: list[dict[str, str]] = []
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                SELECT id, krs, status, share_capital, vat_status, bank_accounts_json,
                       address_street, address_city
                FROM companies
                WHERE id = %s
                """,
                (company_id,),
            )
            c = await cur.fetchone()
            if not c:
                raise HTTPException(status_code=404, detail="Spółka nie istnieje.")

            if c.get("status") != "AKTYWNY":
                alerts.append({"level": "danger", "text": f"Status podmiotu: {c.get('status')}"})

            if not c.get("vat_status"):
                alerts.append({"level": "warn", "text": "Brak potwierdzonego statusu VAT na Białej Liście MF"})
            elif c["vat_status"] != "Czynny":
                alerts.append({"level": "warn", "text": f"Status VAT: {c['vat_status']} (nie jest czynnym podatnikiem)"})

            banks = json.loads(c["bank_accounts_json"]) if c.get("bank_accounts_json") else []
            if not banks:
                alerts.append({"level": "warn", "text": "Brak zgłoszonych rachunków bankowych na Białej Liście"})

            if c.get("share_capital") is not None and float(c["share_capital"]) <= 5000:
                alerts.append({"level": "info", "text": f"Niski kapitał zakładowy: {float(c['share_capital']):,.0f} PLN".replace(",", " ")})

            await cur.execute(
                "SELECT COUNT(*) AS cnt FROM relations WHERE company_id = %s AND is_active = 0",
                (company_id,),
            )
            hist_row = await cur.fetchone()
            hist_cnt = int((hist_row or {}).get("cnt") or 0)
            if hist_cnt >= 3:
                alerts.append({"level": "warn", "text": f"Częste zmiany w organach: {hist_cnt} historycznych wpisów w OdpisPelny"})
            elif hist_cnt > 0:
                alerts.append({"level": "info", "text": f"{hist_cnt} historycznych wpisów osób w OdpisPelny"})

            if c.get("address_street") and c.get("address_city"):
                await cur.execute(
                    "SELECT COUNT(*) AS cnt FROM companies WHERE address_street = %s AND address_city = %s AND id <> %s",
                    (c["address_street"], c["address_city"], company_id),
                )
                addr_row = await cur.fetchone()
                addr_cnt = int((addr_row or {}).get("cnt") or 0)
                if addr_cnt > 0:
                    alerts.append({"level": "info", "text": f"Adres współdzielony w bazie z {addr_cnt} inną spółką/spółkami"})

            await cur.execute(
                "SELECT has_nip_on_site, http_status FROM seo_checks WHERE company_id = %s ORDER BY checked_at DESC LIMIT 1",
                (company_id,),
            )
            seo_row = await cur.fetchone()
            if seo_row:
                if seo_row.get("has_nip_on_site") == 0:
                    alerts.append({"level": "warn", "text": "Brak numeru NIP na stronie WWW firmy"})
                if seo_row.get("http_status") and int(seo_row["http_status"]) >= 400:
                    alerts.append({"level": "warn", "text": f"Strona WWW zwraca błąd HTTP {seo_row['http_status']}"})

    return {"company_id": company_id, "alerts": alerts}


@app.get("/company/{krs}")
async def get_company(
    krs: str,
    refresh: bool = Query(default=False, description="Wymuś świeże pobranie z Open API KRS"),
) -> dict[str, Any]:
    """
    Zwraca dane spółki z cache w MariaDB.
    Jeśli nie ma jej w bazie lub refresh=true, pobiera dane z Open API KRS + Białej Listy VAT.
    """
    try:
        krs_num = normalize_krs(krs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pool = _get_pool()

    # 1. Sprawdź cache w bazie (jeśli nie wymuszono odświeżenia)
    if not refresh:
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(
                    """
                    SELECT id, krs, nip, regon, name, legal_form, status,
                           registration_date, share_capital, currency, main_pkd,
                           pkd_json, address_street, address_city, address_postal,
                           address_country, vat_status, bank_accounts_json,
                           website_url, last_krs_sync
                    FROM companies
                    WHERE krs = %s
                    """,
                    (krs_num,),
                )
                row = await cur.fetchone()
                if row:
                    return _format_company_row(row, from_cache=True)

    # 2. Pobierz z Open API KRS + Białej Listy VAT i zapisz do MariaDB
    try:
        bundle = await krs_client.fetch_company_bundle(krs_num)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Błąd pobierania z KRS: {exc}") from exc

    company_id = await _upsert_company_bundle(bundle)

    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                SELECT id, krs, nip, regon, name, legal_form, status,
                       registration_date, share_capital, currency, main_pkd,
                       pkd_json, address_street, address_city, address_postal,
                       address_country, vat_status, bank_accounts_json,
                       website_url, last_krs_sync
                FROM companies
                WHERE id = %s
                """,
                (company_id,),
            )
            row = await cur.fetchone()
            return _format_company_row(row, from_cache=False)


def _format_company_row(row: dict[str, Any], from_cache: bool) -> dict[str, Any]:
    """Konwertuje wiersz MariaDB na czysty JSON."""
    return {
        "id": row["id"],
        "krs": row["krs"],
        "nip": row["nip"],
        "regon": row["regon"],
        "name": row["name"],
        "legal_form": row["legal_form"],
        "status": row["status"],
        "registration_date": str(row["registration_date"]) if row["registration_date"] else None,
        "share_capital": float(row["share_capital"]) if row["share_capital"] is not None else None,
        "currency": row["currency"],
        "main_pkd": row["main_pkd"],
        "pkd_list": json.loads(row["pkd_json"]) if row.get("pkd_json") else [],
        "address": {
            "street": row["address_street"],
            "city": row["address_city"],
            "postal": row["address_postal"],
            "country": row["address_country"],
        },
        "vat_status": row["vat_status"],
        "bank_accounts": json.loads(row["bank_accounts_json"]) if row.get("bank_accounts_json") else [],
        "website_url": row["website_url"],
        "last_krs_sync": str(row["last_krs_sync"]) if row["last_krs_sync"] else None,
        "from_cache": from_cache,
    }


@app.get("/graph/{company_id}")
async def get_company_graph(
    company_id: int,
    depth: int = Query(default=2, ge=1, le=3, description="Głębokość powiązań (1-3)"),
    include_history: bool = Query(default=True, description="Uwzględnij historyczne powiązania z OdpisPelny"),
) -> dict[str, Any]:
    """
    Zwraca graf powiązań osoba <-> spółka oraz spółka <-> spółka do zadanej głębokości
    w formacie gotowym pod Cytoscape.js (nodes + edges).
    """
    pool = _get_pool()
    active_filter = "" if include_history else "AND r.is_active = 1"
    active_filter_2 = "" if include_history else "AND r2.is_active = 1"
    sql = f"""
        WITH RECURSIVE graph AS (
            SELECT
                r.company_id,
                r.person_id,
                r.related_company_id,
                r.role_type,
                r.role_label,
                r.is_active,
                1 AS depth,
                CAST(CONCAT('C', r.company_id, '->P', COALESCE(r.person_id, 0)) AS CHAR(1000)) AS path
            FROM relations r
            WHERE r.company_id = %s
              {active_filter}
              AND (r.person_id IS NOT NULL OR r.related_company_id IS NOT NULL)

            UNION ALL

            SELECT
                r2.company_id,
                r2.person_id,
                r2.related_company_id,
                r2.role_type,
                r2.role_label,
                r2.is_active,
                g.depth + 1 AS depth,
                CONCAT(g.path, '->C', r2.company_id) AS path
            FROM graph g
            JOIN relations r2 ON r2.person_id = g.person_id AND r2.company_id <> g.company_id
            WHERE g.depth < %s
              AND g.person_id IS NOT NULL
              {active_filter_2}
              AND LOCATE(CONCAT('C', r2.company_id), g.path) = 0
        )
        SELECT
            g.depth,
            g.is_active,
            c.id AS company_id,
            c.krs,
            c.name AS company_name,
            p.id AS person_id,
            p.first_name,
            p.last_name,
            rc.id AS related_company_id,
            rc.krs AS related_krs,
            rc.name AS related_company_name,
            g.role_type,
            g.role_label
        FROM graph g
        JOIN companies c ON c.id = g.company_id
        LEFT JOIN persons p ON p.id = g.person_id
        LEFT JOIN companies rc ON rc.id = g.related_company_id
        ORDER BY g.depth, c.name
    """

    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(sql, (company_id, depth))
            rows = await cur.fetchall()

    nodes_map: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str, int]] = set()

    for r in rows:
        c_node_id = f"company_{r['company_id']}"
        if c_node_id not in nodes_map:
            nodes_map[c_node_id] = {
                "data": {
                    "id": c_node_id,
                    "type": "company",
                    "label": r["company_name"],
                    "krs": r["krs"],
                    "depth": r["depth"],
                }
            }

        is_active = int(r["is_active"])
        if r["person_id"] is not None:
            p_node_id = f"person_{r['person_id']}"
            if p_node_id not in nodes_map:
                nodes_map[p_node_id] = {
                    "data": {
                        "id": p_node_id,
                        "type": "person",
                        "label": f"{r['first_name']} {r['last_name']}".strip(),
                    }
                }

            edge_key = (p_node_id, c_node_id, r["role_type"], is_active)
            if edge_key not in seen_edges:
                seen_edges.add(edge_key)
                edges.append(
                    {
                        "data": {
                            "source": p_node_id,
                            "target": c_node_id,
                            "role_type": r["role_type"],
                            "is_active": is_active,
                            "label": (r["role_label"] or r["role_type"]) + ("" if is_active else " (historycznie)"),
                        }
                    }
                )

        if r["related_company_id"] is not None:
            rc_node_id = f"company_{r['related_company_id']}"
            if rc_node_id not in nodes_map:
                nodes_map[rc_node_id] = {
                    "data": {
                        "id": rc_node_id,
                        "type": "company",
                        "label": r["related_company_name"],
                        "krs": r["related_krs"],
                        "depth": r["depth"] + 1,
                    }
                }

            edge_key = (rc_node_id, c_node_id, r["role_type"], is_active)
            if edge_key not in seen_edges:
                seen_edges.add(edge_key)
                edges.append(
                    {
                        "data": {
                            "source": rc_node_id,
                            "target": c_node_id,
                            "role_type": r["role_type"],
                            "is_active": is_active,
                            "label": r["role_label"] or "WSPÓLNIK (SPÓŁKA)",
                        }
                    }
                )

    return {
        "root_company_id": company_id,
        "depth": depth,
        "nodes": list(nodes_map.values()),
        "edges": edges,
    }


class SEOCheckRequest(BaseModel):
    url: str | None = None


@app.post("/seo-check/{company_id}")
async def run_seo_check(
    company_id: int,
    payload: SEOCheckRequest | None = None,
    url: str | None = Query(default=None, description="Adres URL strony WWW firmy"),
) -> dict[str, Any]:
    """
    Uruchamia lekki audyt SEO strony WWW firmy i zapisuje wynik w tabeli `seo_checks`.
    """
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                "SELECT id, krs, nip, name, website_url FROM companies WHERE id = %s",
                (company_id,),
            )
            company = await cur.fetchone()
            if not company:
                raise HTTPException(status_code=404, detail=f"Spółka o id={company_id} nie istnieje.")

    target_url = (payload.url if payload else None) or url or company.get("website_url")
    if not target_url:
        raise HTTPException(
            status_code=400,
            detail="Podaj adres URL (parametr ?url=... lub JSON {\"url\": \"...\"}), ponieważ spółka nie ma zapisanego website_url.",
        )

    try:
        result = await seo_client.check_website(target_url, expected_nip=company.get("nip"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Błąd pobierania strony WWW: {exc}") from exc

    social_json = json.dumps(result.get("social_profiles") or {}, ensure_ascii=False)

    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                INSERT INTO seo_checks (
                    company_id, checked_url, http_status, page_title, meta_description,
                    has_nip_on_site, has_ga_or_gtm, social_profiles_json, source_provider
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    company_id,
                    result["checked_url"],
                    result["http_status"],
                    result["page_title"],
                    result["meta_description"],
                    1 if result["has_nip_on_site"] else (0 if result["has_nip_on_site"] is False else None),
                    1 if result["has_ga_or_gtm"] else 0,
                    social_json,
                    result["source_provider"],
                ),
            )
            check_id = int(cur.lastrowid)

            if not company.get("website_url"):
                await cur.execute(
                    "UPDATE companies SET website_url = %s WHERE id = %s",
                    (result["checked_url"], company_id),
                )

    return {
        "id": check_id,
        "company_id": company_id,
        **result,
    }


@app.get("/companies")
async def list_companies(
    q: str = Query(default="", description="Opcjonalny filtr po nazwie, KRS lub NIP"),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict[str, Any]]:
    """Zwraca listę ostatnio zsynchronizowanych spółek z bazy MariaDB."""
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            if q.strip():
                like_q = f"%{q.strip()}%"
                await cur.execute(
                    """
                    SELECT id, krs, nip, name, address_city, status, vat_status, website_url, last_krs_sync
                    FROM companies
                    WHERE name LIKE %s OR krs LIKE %s OR nip LIKE %s
                    ORDER BY last_krs_sync DESC
                    LIMIT %s
                    """,
                    (like_q, like_q, like_q, limit),
                )
            else:
                await cur.execute(
                    """
                    SELECT id, krs, nip, name, address_city, status, vat_status, website_url, last_krs_sync
                    FROM companies
                    ORDER BY last_krs_sync DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            rows = await cur.fetchall()
            for r in rows:
                if r.get("last_krs_sync"):
                    r["last_krs_sync"] = str(r["last_krs_sync"])
            return list(rows)


@app.get("/search")
async def search_entities(
    q: str = Query(..., min_length=2, description="Fraza: nazwa spółki, KRS, NIP lub nazwisko/imię osoby"),
    limit: int = Query(default=15, ge=1, le=50),
) -> dict[str, Any]:
    """Wyszukuje spółki oraz osoby (wraz z ich powiązanymi spółkami) w lokalnej bazie MariaDB."""
    term = f"%{q.strip()}%"
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                SELECT id, krs, nip, name, address_city, status
                FROM companies
                WHERE name LIKE %s OR krs LIKE %s OR nip LIKE %s
                ORDER BY last_krs_sync DESC
                LIMIT %s
                """,
                (term, term, term, limit),
            )
            companies = list(await cur.fetchall())

            await cur.execute(
                """
                SELECT
                    p.id AS person_id,
                    p.first_name,
                    p.last_name,
                    c.id AS company_id,
                    c.krs,
                    c.name AS company_name,
                    r.role_type,
                    r.role_label
                FROM persons p
                JOIN relations r ON r.person_id = p.id AND r.is_active = 1
                JOIN companies c ON c.id = r.company_id
                WHERE p.first_name LIKE %s
                   OR p.last_name LIKE %s
                   OR CONCAT(p.first_name, ' ', p.last_name) LIKE %s
                ORDER BY p.last_name, p.first_name
                LIMIT %s
                """,
                (term, term, term, limit),
            )
            persons = list(await cur.fetchall())

    return {"companies": companies, "persons": persons}


@app.get("/person/{person_id}/companies")
async def get_person_companies(person_id: int) -> dict[str, Any]:
    """Zwraca wszystkie spółki, w których dana osoba pełni funkcję lub ma udziały."""
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                "SELECT id, first_name, last_name FROM persons WHERE id = %s",
                (person_id,),
            )
            person = await cur.fetchone()
            if not person:
                raise HTTPException(status_code=404, detail=f"Osoba o id={person_id} nie istnieje.")

            await cur.execute(
                """
                SELECT
                    c.id AS company_id,
                    c.krs,
                    c.name,
                    c.status,
                    r.role_type,
                    r.role_label,
                    r.shares_percent
                FROM relations r
                JOIN companies c ON c.id = r.company_id
                WHERE r.person_id = %s
                  AND r.is_active = 1
                ORDER BY c.name
                """,
                (person_id,),
            )
            companies = list(await cur.fetchall())

    return {
        "person": person,
        "companies": companies,
    }


@app.get("/company/{company_id}/financials")
async def get_company_financials(company_id: int) -> dict[str, Any]:
    """Zwraca zapisane sprawozdania finansowe spółki posortowane malejąco wg roku."""
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(
                """
                SELECT fiscal_year, period_start, period_end, currency,
                       revenue, operating_costs, operating_profit, net_profit,
                       total_assets, equity, liabilities, cash_and_equivalents
                FROM financials
                WHERE company_id = %s
                ORDER BY fiscal_year DESC
                """,
                (company_id,),
            )
            rows = list(await cur.fetchall())
            for r in rows:
                for dt_key in ("period_start", "period_end"):
                    if r.get(dt_key):
                        r[dt_key] = str(r[dt_key])
                for num_key in (
                    "revenue",
                    "operating_costs",
                    "operating_profit",
                    "net_profit",
                    "total_assets",
                    "equity",
                    "liabilities",
                    "cash_and_equivalents",
                ):
                    if r.get(num_key) is not None:
                        r[num_key] = float(r[num_key])
    return {"company_id": company_id, "financials": rows}


@app.post("/company/{company_id}/financials/upload")
async def upload_company_financials(
    company_id: int,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Parsuje wgrany plik XML e-Sprawozdania Finansowego i zapisuje dane w tabeli `financials`."""
    pool = _get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute("SELECT id FROM companies WHERE id = %s", (company_id,))
            if not await cur.fetchone():
                raise HTTPException(status_code=404, detail="Spółka nie istnieje.")

    raw_bytes = await file.read()
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Plik XML jest za duży (maks. 10 MB).")

    try:
        records = parse_ekrs_xml(raw_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Błąd parsowania XML e-KRS: {exc}") from exc

    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            for rec in records:
                await cur.execute(
                    """
                    INSERT INTO financials (
                        company_id, fiscal_year, period_start, period_end, currency,
                        revenue, operating_costs, operating_profit, net_profit,
                        total_assets, equity, liabilities, cash_and_equivalents,
                        source_document_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        period_start = VALUES(period_start),
                        currency = VALUES(currency),
                        revenue = VALUES(revenue),
                        operating_costs = VALUES(operating_costs),
                        operating_profit = VALUES(operating_profit),
                        net_profit = VALUES(net_profit),
                        total_assets = VALUES(total_assets),
                        equity = VALUES(equity),
                        liabilities = VALUES(liabilities),
                        cash_and_equivalents = VALUES(cash_and_equivalents)
                    """,
                    (
                        company_id,
                        rec["fiscal_year"],
                        rec["period_start"],
                        rec["period_end"],
                        rec["currency"],
                        rec["revenue"],
                        rec["operating_costs"],
                        rec["operating_profit"],
                        rec["net_profit"],
                        rec["total_assets"],
                        rec["equity"],
                        rec["liabilities"],
                        rec["cash_and_equivalents"],
                        file.filename or "upload.xml",
                    ),
                )

    return await get_company_financials(company_id)
