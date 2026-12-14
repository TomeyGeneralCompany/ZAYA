"""Live Property Auction Scanner, Michigan County Calendar Seeder & AFK Autopilot."""
from __future__ import annotations

from datetime import date, datetime
import hashlib
import os
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from auctions import store as auction_store


def _next_annual_date(month: int, day: int, *, today: date | None = None) -> str:
    t = today or date.today()
    cand = date(t.year, month, day)
    if cand < t:
        cand = date(t.year + 1, month, day)
    return cand.isoformat()


def _lot_key(prefix: str, *parts: str) -> str:
    raw = "|".join(str(p or "").strip().lower() for p in parts)
    return f"{prefix}:{hashlib.sha256(raw.encode()).hexdigest()[:16]}"


def _parse_money(text: str) -> float:
    m = re.search(r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*([km])?\b", text or "", re.IGNORECASE)
    if not m:
        return 0.0
    val = float(m.group(1).replace(",", ""))
    suf = (m.group(2) or "").lower()
    if suf == "k":
        val *= 1_000.0
    elif suf == "m":
        val *= 1_000_000.0
    return round(val, 2)


def _parse_acres(text: str) -> float:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(?:acres?|ac\.?)\b", text or "", re.IGNORECASE)
    return float(m.group(1)) if m else 0.0


def _extract_date(text: str) -> str:
    m = re.search(
        r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+20\d{2}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2})\b",
        text or "",
        re.IGNORECASE,
    )
    return m.group(1) if m else ""


def seed_michigan_auction_portals(conn, *, today: date | None = None) -> dict[str, int]:
    """Seed core Michigan & Northwest MI real-estate & tax-foreclosure auction portals."""
    t = today or date.today()
    aug_primary = _next_annual_date(8, 15, today=t)
    nov_reoffer = _next_annual_date(11, 1, today=t)
    dnr_sale = _next_annual_date(9, 10, today=t)

    portals = [
        {
            "lot_key": "portal:mi-tax-sale-manistee-primary",
            "title": "Manistee County Tax Foreclosure Auction (Primary — Minimum Bid)",
            "county": "Manistee",
            "state": "MI",
            "property_type": "single_family",
            "auction_type": "tax_foreclosure",
            "source": "tax-sale.info",
            "url": "https://www.tax-sale.info/",
            "opening_bid": 2500.0,
            "auction_date": aug_primary,
            "registration_due": _next_annual_date(8, 5, today=t),
            "deal_score": 82,
            "summary": "Official Michigan County Treasurer tax-foreclosed parcels for Manistee County. Check deposit & registration rules on tax-sale.info before bidding.",
        },
        {
            "lot_key": "portal:mi-tax-sale-manistee-reoffer",
            "title": "Manistee & NW Michigan Tax Foreclosure Re-Offer Auction (No Minimum Bid)",
            "county": "Manistee",
            "state": "MI",
            "property_type": "vacant_land",
            "auction_type": "tax_foreclosure",
            "source": "tax-sale.info",
            "url": "https://www.tax-sale.info/",
            "opening_bid": 100.0,
            "auction_date": nov_reoffer,
            "registration_due": _next_annual_date(10, 20, today=t),
            "deal_score": 88,
            "summary": "Fall second-round no-minimum-bid auction for unsold Manistee, Mason, Lake, Benzie & Wexford tax-foreclosed lots.",
        },
        {
            "lot_key": "portal:mi-dnr-land-auctions",
            "title": "Michigan DNR Surplus Public Land & Acreage Auctions",
            "county": "Northern MI",
            "state": "MI",
            "property_type": "acreage",
            "auction_type": "government_land",
            "source": "michigan.gov/dnr",
            "url": "https://www.michigan.gov/dnr/managing-resources/real-estate/land-sales",
            "opening_bid": 1500.0,
            "auction_date": dnr_sale,
            "deal_score": 78,
            "summary": "State of Michigan DNR sealed-bid & online surplus parcel auctions across Northern Michigan counties.",
        },
        {
            "lot_key": "portal:hud-homestore-mi",
            "title": "HUD Home Store — Michigan FHA Foreclosure Bidding Portal",
            "county": "Michigan",
            "state": "MI",
            "property_type": "single_family",
            "auction_type": "hud_foreclosure",
            "source": "hudhomestore.gov",
            "url": "https://www.hudhomestore.gov/",
            "opening_bid": 45000.0,
            "deal_score": 74,
            "summary": "FHA-foreclosed single-family and multi-family homes in Michigan; investor bidding opens after owner-occupant window.",
        },
        {
            "lot_key": "portal:manistee-sheriff-sales",
            "title": "Manistee County Sheriff Mortgage Foreclosure Sales (Courthouse Steps)",
            "county": "Manistee",
            "state": "MI",
            "property_type": "single_family",
            "auction_type": "sheriff_sale",
            "source": "manisteecountymi.gov",
            "url": "https://www.manisteecountymi.gov/",
            "opening_bid": 35000.0,
            "deal_score": 76,
            "summary": "Weekly/scheduled mortgage foreclosure auctions at Manistee County Courthouse. Check statutory redemption & senior title liens.",
        },
        {
            "lot_key": "portal:bid4assets-michigan",
            "title": "Bid4Assets — Michigan County Tax & Real Estate Online Auctions",
            "county": "Michigan",
            "state": "MI",
            "property_type": "single_family",
            "auction_type": "tax_foreclosure",
            "source": "bid4assets.com",
            "url": "https://www.bid4assets.com/michigan",
            "opening_bid": 1000.0,
            "deal_score": 75,
            "summary": "Online real estate & county tax deed auctions across Michigan with deposit-gated live bidding.",
        },
    ]

    found = 0
    new_n = 0
    for item in portals:
        _, is_new = auction_store.upsert_lot(conn, item)
        found += 1
        new_n += int(is_new)
    return {"found": found, "new": new_n}


def _default_search_fn(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Use El Grande's existing multi-search helper if available, else return empty safely."""
    try:
        import httpx
        from acquisitions import scanner as acq_scanner
        with httpx.Client(timeout=14.0) as cli:
            return list(acq_scanner._search_web_multi(cli, query, max_results=max_results))
    except Exception:
        return []


def _infer_property_type(blob: str) -> str:
    low = blob.lower()
    if any(k in low for k in ("duplex", "triplex", "fourplex", "multi-family", "multifamily", "apartment")):
        return "multi_family"
    if any(k in low for k in ("commercial", "warehouse", "retail", "storefront", "industrial")):
        return "commercial"
    if any(k in low for k in ("lakefront", "waterfront", "riverfront", "frontage")):
        return "lakefront"
    if any(k in low for k in ("acres", "acreage", "hunting land", "timber", "wooded lot")):
        return "acreage"
    if any(k in low for k in ("vacant land", "vacant lot", "building lot", "parcel")):
        return "vacant_land"
    return "single_family"


def _infer_auction_type(blob: str, host: str) -> str:
    low = f"{blob} {host}".lower()
    if "tax-sale" in low or "tax foreclosure" in low or "tax deed" in low or "treasurer" in low:
        return "tax_foreclosure"
    if "hud" in low:
        return "hud_foreclosure"
    if "sheriff" in low:
        return "sheriff_sale"
    if "dnr" in low or "govdeals" in low or "gsa" in low:
        return "government_land"
    return "bank_auction"


def scan_property_auctions(
    conn,
    *,
    counties: list[str] | None = None,
    max_bid_budget: float | None = None,
    max_per_query: int = 6,
    search_fn: Callable[[str, int], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """Seed Michigan portals and run live web discovery for active property auction lots."""
    started = datetime.now().isoformat(timespec="seconds")
    seed_res = seed_michigan_auction_portals(conn)

    raw_counties = auction_store.get_setting(
        conn, "target_counties", "Manistee, Mason, Benzie, Lake, Wexford, Grand Traverse"
    )
    county_list = counties or [c.strip() for c in raw_counties.split(",") if c.strip()] or ["Manistee"]
    budget = max_bid_budget if max_bid_budget is not None else float(
        auction_store.get_setting(conn, "max_bid_budget", "75000") or "75000"
    )

    county_expr = " OR ".join(f'"{c}"' for c in county_list[:4])
    queries = [
        f'site:tax-sale.info Michigan ({county_expr})',
        f'site:auction.com Michigan foreclosure ({county_expr})',
        f'site:bid4assets.com Michigan (real estate OR tax OR land)',
        f'site:govdeals.com Michigan ("real estate" OR "vacant land" OR "house" OR "parcel")',
        f'("property auction" OR "tax foreclosure auction" OR "sheriff sale") Michigan ({county_expr})',
    ]

    fn = search_fn or _default_search_fn
    found = seed_res["found"]
    new_n = seed_res["new"]
    seen_urls: set[str] = set()

    for q in queries:
        try:
            hits = fn(q, max_per_query) or []
        except Exception:
            hits = []
        for h in hits:
            url = str(h.get("url") or "").strip()
            title = str(h.get("title") or "").strip()
            snippet = str(h.get("snippet") or "").strip()
            if not url or not title or url in seen_urls:
                continue
            seen_urls.add(url)
            host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
            blob = f"{title} {snippet}"
            bid = _parse_money(blob)
            if budget > 0 and bid > budget * 1.5:
                continue
            matched_county = next((c for c in county_list if c.lower() in blob.lower()), "Michigan")
            lot = {
                "lot_key": _lot_key("prop", url, title),
                "title": title[:180],
                "county": matched_county,
                "state": "MI",
                "property_type": _infer_property_type(blob),
                "auction_type": _infer_auction_type(blob, host),
                "source": host or "web",
                "url": url,
                "opening_bid": bid,
                "current_bid": bid,
                "acres": _parse_acres(blob),
                "auction_date": _extract_date(blob),
                "summary": snippet[:500],
            }
            _, is_new = auction_store.upsert_lot(conn, lot)
            found += 1
            new_n += int(is_new)

    auction_store.record_run(
        conn,
        kind="property_scan",
        found_count=found,
        new_count=new_n,
        detail=f"Scanned Michigan property auctions ({', '.join(county_list[:4])}; cap ${budget:,.0f})",
        started_at=started,
    )
    return {"found": found, "new": new_n}


_autopilot_started = False
_autopilot_lock = threading.Lock()
_stop_event = threading.Event()


def start_auction_autopilot_thread(*, interval_s: float = 3600.0) -> None:
    """Start quiet background daemon thread that scans property auctions when autopilot is enabled."""
    global _autopilot_started
    with _autopilot_lock:
        if _autopilot_started:
            return
        _autopilot_started = True

    def _loop() -> None:
        while not _stop_event.is_set():
            try:
                with auction_store.connect() as conn:
                    enabled = auction_store.get_setting(conn, "autopilot_enabled", "0") == "1"
                    if enabled:
                        scan_property_auctions(conn)
            except Exception:
                pass
            _stop_event.wait(max(60.0, float(interval_s)))

    t = threading.Thread(target=_loop, name="el-grande-property-auctions", daemon=True)
    t.start()
