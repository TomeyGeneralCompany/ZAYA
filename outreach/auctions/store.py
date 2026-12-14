"""SQLite persistence layer for El Grande Property Auctions."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any

from auctions.underwriter import underwrite_auction_lot


SCHEMA = """
CREATE TABLE IF NOT EXISTS property_auctions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_key             TEXT UNIQUE NOT NULL,
    title               TEXT NOT NULL,
    address             TEXT DEFAULT '',
    county              TEXT DEFAULT '',
    state               TEXT DEFAULT 'MI',
    parcel_id           TEXT DEFAULT '',
    property_type       TEXT DEFAULT 'single_family',
    auction_type        TEXT DEFAULT 'tax_foreclosure',
    source              TEXT DEFAULT '',
    url                 TEXT DEFAULT '',
    opening_bid         REAL DEFAULT 0.0,
    current_bid         REAL DEFAULT 0.0,
    estimated_arv       REAL DEFAULT 0.0,
    estimated_rehab     REAL DEFAULT 0.0,
    monthly_rent_est    REAL DEFAULT 0.0,
    acres               REAL DEFAULT 0.0,
    buyer_premium_pct   REAL DEFAULT 5.0,
    flip_max_bid        REAL DEFAULT 0.0,
    rental_max_bid      REAL DEFAULT 0.0,
    recommended_max_bid REAL DEFAULT 0.0,
    pm_cap_rate_pct     REAL DEFAULT 0.0,
    deal_score          INTEGER DEFAULT 50,
    verdict             TEXT DEFAULT '',
    risk_flags_json     TEXT DEFAULT '[]',
    auction_date        TEXT DEFAULT '',
    registration_due    TEXT DEFAULT '',
    status              TEXT DEFAULT 'watching',
    notes               TEXT DEFAULT '',
    summary             TEXT DEFAULT '',
    discovered_at       TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS property_auction_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    found_count INTEGER DEFAULT 0,
    new_count   INTEGER DEFAULT 0,
    detail      TEXT DEFAULT '',
    started_at  TEXT NOT NULL,
    finished_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS property_auction_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_prop_auctions_status ON property_auctions(status);
CREATE INDEX IF NOT EXISTS idx_prop_auctions_score ON property_auctions(deal_score DESC);
CREATE INDEX IF NOT EXISTS idx_prop_auctions_county ON property_auctions(county);
"""


def _default_db_path() -> Path:
    try:
        from config import DB_PATH
        return Path(DB_PATH)
    except Exception:
        return Path.home() / ".local" / "share" / "el-grande" / "outlead" / "leads.db"


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else _default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript(SCHEMA)
    return conn


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM property_auction_settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO property_auction_settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, str(value), now),
    )
    conn.commit()


def upsert_lot(conn: sqlite3.Connection, lot: dict[str, Any]) -> tuple[int, bool]:
    """Insert or update a property auction lot with fresh deterministic underwriting."""
    now = datetime.now().isoformat(timespec="seconds")
    uw = underwrite_auction_lot(
        opening_bid=float(lot.get("opening_bid") or 0.0),
        current_bid=float(lot.get("current_bid") or 0.0),
        estimated_arv=float(lot.get("estimated_arv") or 0.0),
        estimated_rehab=float(lot.get("estimated_rehab") or 0.0),
        monthly_rent_est=float(lot.get("monthly_rent_est") or 0.0),
        auction_type=str(lot.get("auction_type") or "tax_foreclosure"),
        property_type=str(lot.get("property_type") or "single_family"),
        buyer_premium_pct=float(lot.get("buyer_premium_pct") if lot.get("buyer_premium_pct") is not None else 5.0),
        county=str(lot.get("county") or ""),
    )

    existing = conn.execute(
        "SELECT id, status, notes, estimated_arv, estimated_rehab, monthly_rent_est FROM property_auctions WHERE lot_key = ?",
        (lot["lot_key"],),
    ).fetchone()

    if existing:
        # Preserve operator's manual ARV/rehab/rent/notes if scanner didn't supply newer numbers
        arv = float(lot.get("estimated_arv") or 0.0) or float(existing["estimated_arv"] or 0.0)
        rehab = float(lot.get("estimated_rehab") or 0.0) or float(existing["estimated_rehab"] or 0.0)
        rent = float(lot.get("monthly_rent_est") or 0.0) or float(existing["monthly_rent_est"] or 0.0)
        if arv != float(lot.get("estimated_arv") or 0.0) or rehab != float(lot.get("estimated_rehab") or 0.0) or rent != float(lot.get("monthly_rent_est") or 0.0):
            uw = underwrite_auction_lot(
                opening_bid=float(lot.get("opening_bid") or 0.0),
                current_bid=float(lot.get("current_bid") or 0.0),
                estimated_arv=arv,
                estimated_rehab=rehab,
                monthly_rent_est=rent,
                auction_type=str(lot.get("auction_type") or "tax_foreclosure"),
                property_type=str(lot.get("property_type") or "single_family"),
                buyer_premium_pct=float(lot.get("buyer_premium_pct") if lot.get("buyer_premium_pct") is not None else 5.0),
                county=str(lot.get("county") or ""),
            )
        conn.execute(
            """
            UPDATE property_auctions
            SET title = ?, address = COALESCE(NULLIF(?, ''), address),
                county = COALESCE(NULLIF(?, ''), county),
                state = COALESCE(NULLIF(?, ''), state),
                parcel_id = COALESCE(NULLIF(?, ''), parcel_id),
                property_type = ?, auction_type = ?, source = ?, url = ?,
                opening_bid = CASE WHEN ? > 0 THEN ? ELSE opening_bid END,
                current_bid = CASE WHEN ? > 0 THEN ? ELSE current_bid END,
                estimated_arv = ?, estimated_rehab = ?, monthly_rent_est = ?,
                acres = CASE WHEN ? > 0 THEN ? ELSE acres END,
                buyer_premium_pct = ?,
                flip_max_bid = ?, rental_max_bid = ?, recommended_max_bid = ?,
                pm_cap_rate_pct = ?, deal_score = ?, verdict = ?, risk_flags_json = ?,
                auction_date = COALESCE(NULLIF(?, ''), auction_date),
                registration_due = COALESCE(NULLIF(?, ''), registration_due),
                summary = COALESCE(NULLIF(?, ''), summary),
                updated_at = ?
            WHERE id = ?
            """,
            (
                str(lot.get("title") or "").strip(),
                str(lot.get("address") or "").strip(),
                str(lot.get("county") or "").strip(),
                str(lot.get("state") or "MI").strip(),
                str(lot.get("parcel_id") or "").strip(),
                str(lot.get("property_type") or "single_family").strip(),
                str(lot.get("auction_type") or "tax_foreclosure").strip(),
                str(lot.get("source") or "").strip(),
                str(lot.get("url") or "").strip(),
                float(lot.get("opening_bid") or 0.0),
                float(lot.get("opening_bid") or 0.0),
                float(lot.get("current_bid") or 0.0),
                float(lot.get("current_bid") or 0.0),
                arv,
                rehab,
                rent,
                float(lot.get("acres") or 0.0),
                float(lot.get("acres") or 0.0),
                uw["buyer_premium_pct"],
                uw["flip_max_bid"],
                uw["rental_max_bid"],
                uw["recommended_max_bid"],
                uw["pm_cap_rate_pct"],
                int(lot.get("deal_score") or uw["deal_score"]),
                uw["verdict"],
                json.dumps(uw["risk_flags"]),
                str(lot.get("auction_date") or "").strip(),
                str(lot.get("registration_due") or "").strip(),
                str(lot.get("summary") or "").strip(),
                now,
                int(existing["id"]),
            ),
        )
        conn.commit()
        return int(existing["id"]), False

    cur = conn.execute(
        """
        INSERT INTO property_auctions (
            lot_key, title, address, county, state, parcel_id, property_type,
            auction_type, source, url, opening_bid, current_bid, estimated_arv,
            estimated_rehab, monthly_rent_est, acres, buyer_premium_pct,
            flip_max_bid, rental_max_bid, recommended_max_bid, pm_cap_rate_pct,
            deal_score, verdict, risk_flags_json, auction_date, registration_due,
            status, notes, summary, discovered_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(lot["lot_key"]),
            str(lot.get("title") or "").strip(),
            str(lot.get("address") or "").strip(),
            str(lot.get("county") or "").strip(),
            str(lot.get("state") or "MI").strip(),
            str(lot.get("parcel_id") or "").strip(),
            str(lot.get("property_type") or "single_family").strip(),
            str(lot.get("auction_type") or "tax_foreclosure").strip(),
            str(lot.get("source") or "").strip(),
            str(lot.get("url") or "").strip(),
            float(lot.get("opening_bid") or 0.0),
            float(lot.get("current_bid") or 0.0),
            float(lot.get("estimated_arv") or 0.0),
            float(lot.get("estimated_rehab") or 0.0),
            float(lot.get("monthly_rent_est") or 0.0),
            float(lot.get("acres") or 0.0),
            uw["buyer_premium_pct"],
            uw["flip_max_bid"],
            uw["rental_max_bid"],
            uw["recommended_max_bid"],
            uw["pm_cap_rate_pct"],
            int(lot.get("deal_score") or uw["deal_score"]),
            uw["verdict"],
            json.dumps(uw["risk_flags"]),
            str(lot.get("auction_date") or "").strip(),
            str(lot.get("registration_due") or "").strip(),
            str(lot.get("status") or "watching").strip(),
            str(lot.get("notes") or "").strip(),
            str(lot.get("summary") or "").strip(),
            now,
            now,
        ),
    )
    conn.commit()
    return int(cur.lastrowid), True


def update_lot_underwriting(
    conn: sqlite3.Connection,
    lot_id: int,
    *,
    opening_bid: float | None = None,
    current_bid: float | None = None,
    estimated_arv: float | None = None,
    estimated_rehab: float | None = None,
    monthly_rent_est: float | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM property_auctions WHERE id = ?", (lot_id,)).fetchone()
    if not row:
        return None
    ob = float(row["opening_bid"]) if opening_bid is None else float(opening_bid)
    cb = float(row["current_bid"]) if current_bid is None else float(current_bid)
    arv = float(row["estimated_arv"]) if estimated_arv is None else float(estimated_arv)
    rehab = float(row["estimated_rehab"]) if estimated_rehab is None else float(estimated_rehab)
    rent = float(row["monthly_rent_est"]) if monthly_rent_est is None else float(monthly_rent_est)
    st = str(row["status"]) if status is None else status.strip()
    nt = str(row["notes"]) if notes is None else notes.strip()

    uw = underwrite_auction_lot(
        opening_bid=ob,
        current_bid=cb,
        estimated_arv=arv,
        estimated_rehab=rehab,
        monthly_rent_est=rent,
        auction_type=str(row["auction_type"]),
        property_type=str(row["property_type"]),
        buyer_premium_pct=float(row["buyer_premium_pct"]),
        county=str(row["county"]),
    )
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        UPDATE property_auctions
        SET opening_bid = ?, current_bid = ?, estimated_arv = ?, estimated_rehab = ?,
            monthly_rent_est = ?, flip_max_bid = ?, rental_max_bid = ?,
            recommended_max_bid = ?, pm_cap_rate_pct = ?, deal_score = ?,
            verdict = ?, risk_flags_json = ?, status = ?, notes = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            ob, cb, arv, rehab, rent,
            uw["flip_max_bid"], uw["rental_max_bid"], uw["recommended_max_bid"],
            uw["pm_cap_rate_pct"], uw["deal_score"], uw["verdict"],
            json.dumps(uw["risk_flags"]), st, nt, now, lot_id,
        ),
    )
    conn.commit()
    return get_lot(conn, lot_id)


def get_lot(conn: sqlite3.Connection, lot_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM property_auctions WHERE id = ?", (lot_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["risk_flags"] = json.loads(item.get("risk_flags_json") or "[]")
    except ValueError:
        item["risk_flags"] = []
    return item


def delete_lot(conn: sqlite3.Connection, lot_id: int) -> bool:
    cur = conn.execute("DELETE FROM property_auctions WHERE id = ?", (lot_id,))
    conn.commit()
    return cur.rowcount > 0


def list_lots(
    conn: sqlite3.Connection,
    *,
    status: str = "",
    auction_type: str = "",
    county: str = "",
    limit: int = 120,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if auction_type and auction_type != "all":
        clauses.append("auction_type = ?")
        params.append(auction_type)
    if county:
        clauses.append("LOWER(county) LIKE ?")
        params.append(f"%{county.lower()}%")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(500, int(limit))))
    rows = conn.execute(
        f"SELECT * FROM property_auctions {where} ORDER BY deal_score DESC, updated_at DESC LIMIT ?",
        params,
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            item["risk_flags"] = json.loads(item.get("risk_flags_json") or "[]")
        except ValueError:
            item["risk_flags"] = []
        out.append(item)
    return out


def record_run(
    conn: sqlite3.Connection,
    *,
    kind: str,
    found_count: int,
    new_count: int,
    detail: str,
    started_at: str | None = None,
) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO property_auction_runs (kind, found_count, new_count, detail, started_at, finished_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (kind, int(found_count), int(new_count), detail[:500], started_at or now, now),
    )
    conn.commit()


def dashboard_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) FROM property_auctions").fetchone()[0]
    bid_ready = conn.execute("SELECT COUNT(*) FROM property_auctions WHERE status = 'bid_ready'").fetchone()[0]
    strong = conn.execute("SELECT COUNT(*) FROM property_auctions WHERE deal_score >= 70 AND status != 'passed'").fetchone()[0]
    tax_sales = conn.execute("SELECT COUNT(*) FROM property_auctions WHERE auction_type = 'tax_foreclosure' AND status != 'passed'").fetchone()[0]
    runs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM property_auction_runs ORDER BY id DESC LIMIT 8"
        ).fetchall()
    ]
    return {
        "total_lots": int(total),
        "bid_ready": int(bid_ready),
        "strong_deals": int(strong),
        "tax_foreclosure_lots": int(tax_sales),
        "autopilot_enabled": get_setting(conn, "autopilot_enabled", "0") == "1",
        "target_counties": get_setting(conn, "target_counties", "Manistee, Mason, Benzie, Lake, Wexford, Grand Traverse"),
        "max_bid_budget": float(get_setting(conn, "max_bid_budget", "75000") or "75000"),
        "recent_runs": runs,
    }
