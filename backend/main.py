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
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from backend.krs_client import KRSClient, normalize_krs

load_dotenv()

# Globalna pula połączeń do MariaDB (mały rozmiar pod skromny VPS)
db_pool: aiomysql.Pool | None = None
krs_client = KRSClient()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool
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


def _get_pool() -> aiomysql.Pool:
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


async def _upsert_company_bundle(bundle: dict[str, Any]) -> int:
    """Zapisuje lub aktualizuje spółkę, osoby i relacje w MariaDB."""
    c = bundle["company"]
    relations = bundle["persons_and_relations"]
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

            # Odśwież aktywne relacje z KRS_AKTUALNY dla tej spółki
            await cur.execute(
                "DELETE FROM relations WHERE company_id = %s AND source = 'KRS_AKTUALNY'",
                (company_id,),
            )

            for item in relations:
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
                    VALUES (%s, %s, %s, %s, 1, 'KRS_AKTUALNY')
                    """,
                    (
                        company_id,
                        person_id,
                        item["role_type"],
                        item.get("role_label"),
                    ),
                )

    return company_id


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
) -> dict[str, Any]:
    """
    Zwraca graf powiązań osoba <-> spółka do zadanej głębokości
    w formacie gotowym pod Cytoscape.js (nodes + edges).
    """
    pool = _get_pool()
    sql = """
        WITH RECURSIVE graph AS (
            SELECT
                r.company_id,
                r.person_id,
                r.role_type,
                r.role_label,
                1 AS depth,
                CAST(CONCAT('C', r.company_id, '->P', COALESCE(r.person_id, 0)) AS CHAR(1000)) AS path
            FROM relations r
            WHERE r.company_id = %s
              AND r.is_active = 1
              AND r.person_id IS NOT NULL

            UNION ALL

            SELECT
                r2.company_id,
                r2.person_id,
                r2.role_type,
                r2.role_label,
                g.depth + 1 AS depth,
                CONCAT(g.path, '->C', r2.company_id) AS path
            FROM graph g
            JOIN relations r2 ON r2.person_id = g.person_id AND r2.company_id <> g.company_id
            WHERE g.depth < %s
              AND r2.is_active = 1
              AND LOCATE(CONCAT('C', r2.company_id), g.path) = 0
        )
        SELECT
            g.depth,
            c.id AS company_id,
            c.krs,
            c.name AS company_name,
            p.id AS person_id,
            p.first_name,
            p.last_name,
            g.role_type,
            g.role_label
        FROM graph g
        JOIN companies c ON c.id = g.company_id
        LEFT JOIN persons p ON p.id = g.person_id
        ORDER BY g.depth, c.name
    """

    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(sql, (company_id, depth))
            rows = await cur.fetchall()

    nodes_map: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()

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

            edge_key = (p_node_id, c_node_id, r["role_type"])
            if edge_key not in seen_edges:
                seen_edges.add(edge_key)
                edges.append(
                    {
                        "data": {
                            "source": p_node_id,
                            "target": c_node_id,
                            "role_type": r["role_type"],
                            "label": r["role_label"] or r["role_type"],
                        }
                    }
                )

    return {
        "root_company_id": company_id,
        "depth": depth,
        "nodes": list(nodes_map.values()),
        "edges": edges,
    }
