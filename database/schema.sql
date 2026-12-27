-- =====================================================================
-- Portal Rejestry & Widoczność (rotten)
-- Baza danych: MariaDB 10.6+ (hosting cyber_Folks / covssin2)
-- Kodowanie: utf8mb4 / utf8mb4_unicode_ci
-- =====================================================================

SET NAMES utf8mb4;
SET time_zone = '+00:00';
SET FOREIGN_KEY_CHECKS = 0;

-- ---------------------------------------------------------------------
-- 1. companies – podstawowe dane rejestrowe podmiotów (KRS / Biała Lista)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `companies` (
    `id`                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `krs`               CHAR(10)        NOT NULL,
    `nip`               CHAR(10)        DEFAULT NULL,
    `regon`             VARCHAR(14)     DEFAULT NULL,
    `name`              VARCHAR(500)    NOT NULL,
    `legal_form`        VARCHAR(150)    DEFAULT NULL,
    `status`            VARCHAR(50)     DEFAULT 'AKTYWNY', -- np. AKTYWNY, W_LIKWIDACJI, WYKRESLONY
    `registration_date` DATE            DEFAULT NULL,
    `share_capital`     DECIMAL(18, 2)  DEFAULT NULL,
    `currency`          CHAR(3)         DEFAULT 'PLN',
    `main_pkd`          VARCHAR(10)     DEFAULT NULL,
    `pkd_json`          LONGTEXT        DEFAULT NULL,      -- lista wszystkich kodów PKD (JSON)
    `address_street`    VARCHAR(255)    DEFAULT NULL,
    `address_city`      VARCHAR(120)    DEFAULT NULL,
    `address_postal`    VARCHAR(20)     DEFAULT NULL,
    `address_country`   VARCHAR(100)    DEFAULT 'POLSKA',
    `vat_status`        VARCHAR(40)     DEFAULT NULL,      -- np. Czynny, Zwolniony, Niezarejestrowany
    `bank_accounts_json` LONGTEXT       DEFAULT NULL,      -- rachunki z Białej Listy (JSON)
    `website_url`       VARCHAR(500)    DEFAULT NULL,
    `raw_krs_json`      LONGTEXT        DEFAULT NULL,      -- cache surowej odpowiedzi z api-krs.ms.gov.pl
    `last_krs_sync`     DATETIME        DEFAULT NULL,
    `created_at`        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at`        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_companies_krs` (`krs`),
    KEY `idx_companies_nip` (`nip`),
    KEY `idx_companies_regon` (`regon`),
    KEY `idx_companies_city` (`address_city`),
    KEY `idx_companies_name` (`name`(191)),
    KEY `idx_companies_sync` (`last_krs_sync`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 2. persons – osoby fizyczne (zarząd, wspólnicy, prokurenci, rada)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `persons` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `dedup_key`       VARCHAR(191)    NOT NULL,            -- np. znormalizowane "jan|kowalski|850101" lub hash
    `first_name`      VARCHAR(120)    NOT NULL,
    `second_name`     VARCHAR(120)    DEFAULT NULL,
    `last_name`       VARCHAR(150)    NOT NULL,
    `pesel_fragment`  VARCHAR(11)     DEFAULT NULL,        -- maskowany/częściowy, jeśli dostępny w źródle
    `birth_year`      SMALLINT UNSIGNED DEFAULT NULL,
    `notes`           TEXT            DEFAULT NULL,
    `created_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_persons_dedup` (`dedup_key`),
    KEY `idx_persons_fullname` (`last_name`, `first_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 3. relations – krawędzie grafu powiązań (osoba ↔ spółka oraz spółka ↔ spółka)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `relations` (
    `id`                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `company_id`         BIGINT UNSIGNED NOT NULL,         -- spółka docelowa (w której ktoś pełni funkcję / ma udziały)
    `person_id`          BIGINT UNSIGNED DEFAULT NULL,     -- powiązana osoba fizyczna (NULL, jeśli wspólnikiem jest inna spółka)
    `related_company_id` BIGINT UNSIGNED DEFAULT NULL,     -- powiązana spółka-matka/wspólnik (opcjonalne)
    `role_type`          ENUM(
                             'ZARZAD',
                             'WSPOLNIK',
                             'PROKURENT',
                             'RADA_NADZORCZA',
                             'LIKWIDATOR',
                             'BENEFICJENT_CRBR',
                             'INNE'
                         ) NOT NULL,
    `role_label`         VARCHAR(255)    DEFAULT NULL,     -- dokładna funkcja z KRS, np. "PREZES ZARZĄDU"
    `shares_count`       BIGINT UNSIGNED DEFAULT NULL,     -- liczba udziałów/akcji
    `shares_value`       DECIMAL(18, 2)  DEFAULT NULL,     -- wartość nominalna udziałów
    `shares_percent`     DECIMAL(6, 3)   DEFAULT NULL,     -- udział procentowy (np. 51.250)
    `is_active`          TINYINT(1)      NOT NULL DEFAULT 1,
    `valid_from`         DATE            DEFAULT NULL,
    `valid_to`           DATE            DEFAULT NULL,
    `source`             VARCHAR(50)     NOT NULL DEFAULT 'KRS_AKTUALNY', -- np. KRS_AKTUALNY, KRS_PELNY, CRBR
    `created_at`         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at`         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    -- Kluczowe indeksy złożone pod szybkie zapytania grafowe (2–3 stopnie)
    KEY `idx_rel_company_person` (`company_id`, `person_id`, `is_active`),
    KEY `idx_rel_person_company` (`person_id`, `company_id`, `is_active`),
    KEY `idx_rel_company_relcomp` (`company_id`, `related_company_id`, `is_active`),
    KEY `idx_rel_relcomp_company` (`related_company_id`, `company_id`, `is_active`),
    KEY `idx_rel_role_active` (`role_type`, `is_active`),
    CONSTRAINT `fk_rel_company`
        FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_rel_person`
        FOREIGN KEY (`person_id`) REFERENCES `persons` (`id`) ON DELETE CASCADE,
    CONSTRAINT `fk_rel_related_company`
        FOREIGN KEY (`related_company_id`) REFERENCES `companies` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 4. financials – znormalizowane dane ze sprawozdań finansowych (e-KRS / RDF)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `financials` (
    `id`                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `company_id`          BIGINT UNSIGNED NOT NULL,
    `fiscal_year`         SMALLINT UNSIGNED NOT NULL,
    `period_start`        DATE            DEFAULT NULL,
    `period_end`          DATE            DEFAULT NULL,
    `currency`            CHAR(3)         NOT NULL DEFAULT 'PLN',
    `revenue`             DECIMAL(20, 2)  DEFAULT NULL,    -- Przychody netto ze sprzedaży
    `operating_costs`     DECIMAL(20, 2)  DEFAULT NULL,    -- Koszty działalności operacyjnej
    `operating_profit`    DECIMAL(20, 2)  DEFAULT NULL,    -- Zysk/strata z działalności operacyjnej (EBIT)
    `net_profit`          DECIMAL(20, 2)  DEFAULT NULL,    -- Zysk/strata netto
    `total_assets`        DECIMAL(20, 2)  DEFAULT NULL,    -- Aktywa razem
    `equity`              DECIMAL(20, 2)  DEFAULT NULL,    -- Kapitał własny
    `liabilities`         DECIMAL(20, 2)  DEFAULT NULL,    -- Zobowiązania i rezerwy na zobowiązania
    `cash_and_equivalents` DECIMAL(20, 2) DEFAULT NULL,    -- Środki pieniężne
    `source_document_id`  VARCHAR(100)    DEFAULT NULL,    -- ID dokumentu w RDF / e-KRS
    `raw_summary_json`    LONGTEXT        DEFAULT NULL,    -- dodatkowe pozycje z XML/JSON (bez pełnego pliku XML)
    `created_at`          DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at`          DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_financials_company_year` (`company_id`, `fiscal_year`, `period_end`),
    KEY `idx_financials_year` (`fiscal_year`),
    CONSTRAINT `fk_financials_company`
        FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 5. seo_checks – historia badań widoczności firmy w internecie
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `seo_checks` (
    `id`                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `company_id`          BIGINT UNSIGNED NOT NULL,
    `checked_url`         VARCHAR(500)    DEFAULT NULL,
    `http_status`         SMALLINT UNSIGNED DEFAULT NULL,
    `page_title`          VARCHAR(500)    DEFAULT NULL,
    `meta_description`    TEXT            DEFAULT NULL,
    `has_nip_on_site`     TINYINT(1)      DEFAULT NULL,    -- czy NIP z KRS pojawia się w stopce/regulaminie
    `has_ga_or_gtm`       TINYINT(1)      DEFAULT NULL,    -- wykryta analityka (GA4 / GTM)
    `estimated_traffic`   INT UNSIGNED    DEFAULT NULL,    -- szacunkowy ruch organiczny (np. DataForSEO)
    `organic_keywords`    INT UNSIGNED    DEFAULT NULL,    -- liczba słów kluczowych w TOP100
    `visibility_score`    DECIMAL(8, 2)   DEFAULT NULL,    -- własny lub zewnętrzny wskaźnik widoczności
    `google_rating`       DECIMAL(3, 2)   DEFAULT NULL,    -- ocena w Google Maps (np. 4.80)
    `google_reviews_count` INT UNSIGNED   DEFAULT NULL,
    `social_profiles_json` LONGTEXT       DEFAULT NULL,    -- wykryte profile (LinkedIn, FB, IG)
    `serp_mentions_json`  LONGTEXT        DEFAULT NULL,    -- TOP wyniki z Serper / wyszukiwarki
    `source_provider`     VARCHAR(80)     DEFAULT 'httpx', -- np. httpx, serper, dataforseo
    `checked_at`          DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_seo_company_date` (`company_id`, `checked_at` DESC),
    CONSTRAINT `fk_seo_company`
        FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SET FOREIGN_KEY_CHECKS = 1;

-- =====================================================================
-- PRZYKŁAD ZAPYTANIA GRAFOWEGO (MariaDB 10.6+):
-- Znajdź wszystkie osoby i spółki powiązane ze spółką o id = 1
-- do głębokości 2 stopni (spółka -> osoba -> inna spółka).
-- =====================================================================
/*
WITH RECURSIVE graph AS (
    SELECT
        r.company_id,
        r.person_id,
        r.role_type,
        r.role_label,
        1 AS depth,
        CAST(CONCAT('C', r.company_id, '->P', COALESCE(r.person_id, 0)) AS CHAR(1000)) AS path
    FROM relations r
    WHERE r.company_id = 1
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
    WHERE g.depth < 2
      AND r2.is_active = 1
      AND LOCATE(CONCAT('C', r2.company_id), g.path) = 0
)
SELECT
    g.depth,
    c.krs,
    c.name AS company_name,
    p.first_name,
    p.last_name,
    g.role_type,
    g.role_label
FROM graph g
JOIN companies c ON c.id = g.company_id
LEFT JOIN persons p ON p.id = g.person_id
ORDER BY g.depth, c.name;
*/
