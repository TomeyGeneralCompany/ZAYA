"""Flask Blueprint for El Grande Property Auctions & Real Estate Bid Underwriter."""
from __future__ import annotations

import csv
import hashlib
import html
import io
import threading
from typing import Any

from flask import Blueprint, Response, jsonify, request

from auctions import scanner as auction_scanner, store as auction_store
from auctions.underwriter import underwrite_auction_lot
from webui.theme import EL_GRANDE_CSS, shell_close, shell_open

bp = Blueprint("auctions_ui", __name__)

_AUC_CSS = """
.auc-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:16px}
.auc-kpi{background:#009e9a;border:1px solid rgba(255,255,255,.55);border-radius:10px;padding:12px 14px}
.auc-kpi small{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.05em;opacity:.88;font-weight:750}
.auc-kpi strong{display:block;font-size:26px;font-weight:900;margin-top:4px;color:#fff}
.auc-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.auc-field label{display:block;font-size:11px;font-weight:800;letter-spacing:.04em;text-transform:uppercase;margin-bottom:4px}
.auc-field input,.auc-field select,.auc-field textarea{width:100%;box-sizing:border-box}
.auc-table{width:100%;border-collapse:collapse}
.auc-table th,.auc-table td{padding:9px 10px;border-bottom:1px solid rgba(255,255,255,.28);text-align:left;font-size:13px;vertical-align:top}
.auc-table th{font-size:11px;letter-spacing:.05em;text-transform:uppercase;opacity:.9}
.auc-pill{display:inline-block;padding:3px 8px;border-radius:6px;font-size:11px;font-weight:800;background:#00736f;border:1px solid rgba(255,255,255,.45);color:#fff}
.auc-pill.strong{background:#000000;border-color:#fff}
.auc-pill.pass{background:rgba(0,0,0,.35);opacity:.8}
.auc-flags{margin:6px 0 0 16px;padding:0;font-size:12px;opacity:.92}
.auc-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0}
.calc-out{background:#007a76;border:1px solid rgba(255,255,255,.55);border-radius:8px;padding:12px 14px;margin-top:12px}
"""


def _render_auctions_page() -> str:
    with auction_store.connect() as conn:
        if auction_store.dashboard_summary(conn)["total_lots"] == 0:
            auction_scanner.seed_michigan_auction_portals(conn)
        summary = auction_store.dashboard_summary(conn)
        lots = auction_store.list_lots(conn, limit=120)

    auto_on = summary["autopilot_enabled"]
    rows_html = []
    for lot in lots:
        score = int(lot.get("deal_score") or 0)
        pill_cls = "strong" if score >= 75 else ("pass" if lot.get("status") == "passed" else "")
        title = html.escape(str(lot.get("title") or ""))
        url = str(lot.get("url") or "").strip()
        title_link = (
            f'<a href="{html.escape(url)}" target="_blank" rel="noopener" style="color:#fff;font-weight:800">{title}</a>'
            if url.startswith(("http://", "https://"))
            else f"<strong>{title}</strong>"
        )
        flags = lot.get("risk_flags") or []
        flags_html = (
            '<ul class="auc-flags">' + "".join(f"<li>{html.escape(str(f))}</li>" for f in flags[:2]) + "</ul>"
            if flags else ""
        )
        bid_val = max(float(lot.get("current_bid") or 0), float(lot.get("opening_bid") or 0))
        arv_val = float(lot.get("estimated_arv") or 0)
        max_bid = float(lot.get("recommended_max_bid") or 0)
        cap_rate = float(lot.get("pm_cap_rate_pct") or 0)
        lot_id = int(lot["id"])
        status = str(lot.get("status") or "watching")
        status_opts = "".join(
            f'<option value="{st}"' + (" selected" if st == status else "") + f">{st.replace('_', ' ').title()}</option>"
            for st in ("watching", "researching", "bid_ready", "won", "passed")
        )
        rows_html.append(f"""
        <tr>
          <td>
            {title_link}
            <div style="font-size:12px;opacity:.88;margin-top:3px">
              {html.escape(str(lot.get('county') or ''))}, {html.escape(str(lot.get('state') or 'MI'))} ·
              <span class="auc-pill">{html.escape(str(lot.get('auction_type') or '').replace('_', ' '))}</span>
              <span class="auc-pill">{html.escape(str(lot.get('property_type') or '').replace('_', ' '))}</span>
              {('· Date: ' + html.escape(str(lot.get('auction_date')))) if lot.get('auction_date') else ''}
            </div>
            <div style="font-size:12px;opacity:.85;margin-top:3px">{html.escape(str(lot.get('summary') or '')[:220])}</div>
            {flags_html}
          </td>
          <td>
            <div><strong>${bid_val:,.0f}</strong></div>
            <div style="font-size:11px;opacity:.85">ARV: {('$' + f'{arv_val:,.0f}') if arv_val > 0 else '—'}</div>
            <div style="font-size:11px;opacity:.85">Max Bid: {('$' + f'{max_bid:,.0f}') if max_bid > 0 else '—'}</div>
            <div style="font-size:11px;opacity:.85">PM Cap: {(f'{cap_rate:.1f}%') if cap_rate > 0 else '—'}</div>
          </td>
          <td>
            <span class="auc-pill {pill_cls}">{score}/100</span>
            <div style="font-size:11px;font-weight:800;margin-top:4px">{html.escape(str(lot.get('verdict') or ''))}</div>
          </td>
          <td>
            <select onchange="updateLotStatus({lot_id}, this.value)" style="min-width:120px">{status_opts}</select>
            <div style="margin-top:6px">
              <button type="button" onclick="deleteLot({lot_id})" style="padding:4px 8px;font-size:11px">Remove</button>
            </div>
          </td>
        </tr>
        """)

    table_body = "".join(rows_html) or '<tr><td colspan="4">No property auction lots yet. Click <strong>Scan Auctions Now</strong>.</td></tr>'

    body = f"""
<style>{_AUC_CSS}</style>
<div class="auc-kpis">
  <div class="auc-kpi"><small>Tracked Auction Lots</small><strong>{summary['total_lots']}</strong></div>
  <div class="auc-kpi"><small>Strong Deals (70+)</small><strong>{summary['strong_deals']}</strong></div>
  <div class="auc-kpi"><small>Bid Ready</small><strong>{summary['bid_ready']}</strong></div>
  <div class="auc-kpi"><small>Tax Foreclosure Lots</small><strong>{summary['tax_foreclosure_lots']}</strong></div>
</div>

<section class="card">
  <h2>24/7 Property Auction Scanner &amp; Autopilot</h2>
  <p style="margin-bottom:10px">Tracks Michigan county tax-foreclosure auctions (Tax-Sale.info), Michigan DNR surplus land, HUD Home Store, Manistee Sheriff sales, Bid4Assets, Auction.com &amp; GovDeals Real Estate.</p>
  <div class="auc-grid">
    <div class="auc-field">
      <label for="aucCounties">Target Counties (comma-separated)</label>
      <input id="aucCounties" value="{html.escape(summary['target_counties'])}">
    </div>
    <div class="auc-field">
      <label for="aucBudget">Max Bid Budget ($)</label>
      <input id="aucBudget" type="number" min="100" step="500" value="{int(summary['max_bid_budget'])}">
    </div>
  </div>
  <div class="auc-bar">
    <button type="button" onclick="saveSettings()">Save Target Settings</button>
    <button type="button" onclick="scanNow()">Scan Auctions Now</button>
    <button type="button" id="btnAutoToggle" onclick="toggleAutopilot({0 if auto_on else 1})">
      {'Pause 24/7 Autopilot (ON)' if auto_on else 'Start 24/7 Autopilot (OFF)'}
    </button>
    <a href="/api/auctions/export.csv" class="badge" style="text-decoration:none;padding:8px 12px">Export CSV</a>
    <span id="aucMsg" style="font-weight:750"></span>
  </div>
</section>

<section class="card">
  <h2>Add Lot &amp; Instant Flip / Rental Max-Bid Underwriter</h2>
  <div class="auc-grid">
    <div class="auc-field"><label>Title / Address</label><input id="fTitle" placeholder="123 Pine St, Manistee MI — 3bd Tax Deed"></div>
    <div class="auc-field"><label>County</label><input id="fCounty" value="Manistee"></div>
    <div class="auc-field">
      <label>Auction Type</label>
      <select id="fAucType">
        <option value="tax_foreclosure">Tax Foreclosure</option>
        <option value="sheriff_sale">Sheriff Sale</option>
        <option value="hud_foreclosure">HUD Foreclosure</option>
        <option value="government_land">DNR / Gov Land</option>
        <option value="bank_auction">Bank / Private Auction</option>
      </select>
    </div>
    <div class="auc-field">
      <label>Property Type</label>
      <select id="fPropType">
        <option value="single_family">Single Family</option>
        <option value="multi_family">Multi-Family</option>
        <option value="vacant_land">Vacant Land</option>
        <option value="acreage">Acreage</option>
        <option value="lakefront">Lakefront</option>
        <option value="commercial">Commercial</option>
      </select>
    </div>
    <div class="auc-field"><label>Opening / Current Bid ($)</label><input id="fBid" type="number" min="0" value="15000"></div>
    <div class="auc-field"><label>Estimated ARV ($)</label><input id="fArv" type="number" min="0" value="135000"></div>
    <div class="auc-field"><label>Estimated Rehab ($)</label><input id="fRehab" type="number" min="0" value="35000"></div>
    <div class="auc-field"><label>Est. Monthly Rent ($)</label><input id="fRent" type="number" min="0" value="1350"></div>
    <div class="auc-field"><label>Auction Date</label><input id="fDate" placeholder="2026-08-15"></div>
    <div class="auc-field"><label>Listing URL</label><input id="fUrl" placeholder="https://www.tax-sale.info/..."></div>
  </div>
  <div class="auc-bar">
    <button type="button" onclick="previewUnderwrite()">Calculate Max Bid</button>
    <button type="button" onclick="addLot()">Save Lot to Watchlist</button>
  </div>
  <div id="calcResult" class="calc-out" style="display:none"></div>
</section>

<section class="card">
  <h2>Property Auction Watchlist</h2>
  <div style="overflow-x:auto">
    <table class="auc-table">
      <thead>
        <tr>
          <th>Property / Portal</th>
          <th>Bid &amp; Underwriting</th>
          <th>Score / Verdict</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>{table_body}</tbody>
    </table>
  </div>
</section>

<script>
async function postJson(url, data) {{
  const r = await fetch(url, {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify(data || {{}})
  }});
  return r.json();
}}

async function saveSettings() {{
  const res = await postJson("/api/auctions/settings", {{
    target_counties: document.getElementById("aucCounties").value,
    max_bid_budget: Number(document.getElementById("aucBudget").value || 75000)
  }});
  document.getElementById("aucMsg").textContent = res.ok ? "Settings saved." : (res.error || "Error");
}}

async function scanNow() {{
  document.getElementById("aucMsg").textContent = "Scanning Michigan property auction portals…";
  const res = await postJson("/api/auctions/scan", {{}});
  if (res.ok) {{
    document.getElementById("aucMsg").textContent = "Found " + res.found + " lots (" + res.new + " new). Reloading…";
    setTimeout(() => location.reload(), 600);
  }} else {{
    document.getElementById("aucMsg").textContent = res.error || "Scan failed";
  }}
}}

async function toggleAutopilot(enable) {{
  const res = await postJson("/api/auctions/autopilot", {{ enabled: Boolean(enable) }});
  if (res.ok) location.reload();
}}

function readLotForm() {{
  return {{
    title: document.getElementById("fTitle").value,
    county: document.getElementById("fCounty").value,
    auction_type: document.getElementById("fAucType").value,
    property_type: document.getElementById("fPropType").value,
    opening_bid: Number(document.getElementById("fBid").value || 0),
    current_bid: Number(document.getElementById("fBid").value || 0),
    estimated_arv: Number(document.getElementById("fArv").value || 0),
    estimated_rehab: Number(document.getElementById("fRehab").value || 0),
    monthly_rent_est: Number(document.getElementById("fRent").value || 0),
    auction_date: document.getElementById("fDate").value,
    url: document.getElementById("fUrl").value
  }};
}}

async function previewUnderwrite() {{
  const res = await postJson("/api/auctions/underwrite", readLotForm());
  const box = document.getElementById("calcResult");
  box.style.display = "block";
  box.innerHTML = "<strong>" + res.verdict + " (" + res.deal_score + "/100)</strong> · " +
    "Recommended Max Bid: <strong>$" + Number(res.recommended_max_bid).toLocaleString() + "</strong> · " +
    "Flip Max: $" + Number(res.flip_max_bid).toLocaleString() + " (Est Profit $" + Number(res.flip_est_profit).toLocaleString() + ") · " +
    "Rental Max (10% Cap): $" + Number(res.rental_max_bid).toLocaleString() + " (PM Cap " + res.pm_cap_rate_pct + "% / Self " + res.self_cap_rate_pct + "%)";
}}

async function addLot() {{
  const payload = readLotForm();
  if (!payload.title.trim()) {{
    document.getElementById("aucMsg").textContent = "Enter a lot title or address first.";
    return;
  }}
  const res = await postJson("/api/auctions/lots", payload);
  if (res.ok) location.reload();
  else document.getElementById("aucMsg").textContent = res.error || "Could not save lot.";
}}

async function updateLotStatus(id, status) {{
  await postJson("/api/auctions/lots/" + id, {{ status }});
}}

async function deleteLot(id) {{
  const r = await fetch("/api/auctions/lots/" + id, {{ method: "DELETE" }});
  if (r.ok) location.reload();
}}
</script>
"""
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Property Auctions · El Grande</title>'
        f'<style>{EL_GRANDE_CSS}</style></head><body>'
        + shell_open(
            "auctions",
            "Property Auctions",
            "Michigan tax-foreclosure, DNR land, HUD &amp; sheriff real estate auction radar + Flip/Rental max-bid underwriter.",
        )
        + body
        + shell_close()
        + "</body></html>"
    )


@bp.route("/auctions")
def auctions_page():
    return Response(_render_auctions_page(), mimetype="text/html; charset=utf-8")


@bp.route("/api/auctions/summary")
def auctions_summary_api():
    with auction_store.connect() as conn:
        return jsonify({"ok": True, **auction_store.dashboard_summary(conn)})


@bp.route("/api/auctions/lots", methods=["GET", "POST"])
def auctions_lots_api():
    if request.method == "GET":
        with auction_store.connect() as conn:
            lots = auction_store.list_lots(
                conn,
                status=request.args.get("status", ""),
                auction_type=request.args.get("auction_type", ""),
                county=request.args.get("county", ""),
            )
        return jsonify({"ok": True, "lots": lots})

    data = request.get_json(force=True, silent=True) or {}
    title = str(data.get("title") or "").strip()
    if not title:
        return jsonify({"ok": False, "error": "Title is required."}), 400
    raw_key = f"manual|{title}|{data.get('url', '')}|{data.get('parcel_id', '')}"
    lot_key = "manual:" + hashlib.sha256(raw_key.lower().encode()).hexdigest()[:16]
    lot_payload = dict(data)
    lot_payload["lot_key"] = lot_key
    with auction_store.connect() as conn:
        lot_id, created = auction_store.upsert_lot(conn, lot_payload)
        lot = auction_store.get_lot(conn, lot_id)
    return jsonify({"ok": True, "created": created, "lot": lot})


@bp.route("/api/auctions/lots/<int:lot_id>", methods=["POST", "DELETE"])
def auctions_lot_detail_api(lot_id: int):
    with auction_store.connect() as conn:
        if request.method == "DELETE":
            deleted = auction_store.delete_lot(conn, lot_id)
            return jsonify({"ok": deleted}), (200 if deleted else 404)
        data = request.get_json(force=True, silent=True) or {}
        updated = auction_store.update_lot_underwriting(
            conn,
            lot_id,
            opening_bid=data.get("opening_bid"),
            current_bid=data.get("current_bid"),
            estimated_arv=data.get("estimated_arv"),
            estimated_rehab=data.get("estimated_rehab"),
            monthly_rent_est=data.get("monthly_rent_est"),
            status=data.get("status"),
            notes=data.get("notes"),
        )
        if not updated:
            return jsonify({"ok": False, "error": "Lot not found."}), 404
        return jsonify({"ok": True, "lot": updated})


@bp.route("/api/auctions/underwrite", methods=["POST"])
def auctions_underwrite_api():
    data = request.get_json(force=True, silent=True) or {}
    res = underwrite_auction_lot(
        opening_bid=float(data.get("opening_bid") or 0.0),
        current_bid=float(data.get("current_bid") or 0.0),
        estimated_arv=float(data.get("estimated_arv") or 0.0),
        estimated_rehab=float(data.get("estimated_rehab") or 0.0),
        monthly_rent_est=float(data.get("monthly_rent_est") or 0.0),
        auction_type=str(data.get("auction_type") or "tax_foreclosure"),
        property_type=str(data.get("property_type") or "single_family"),
        county=str(data.get("county") or ""),
    )
    return jsonify({"ok": True, **res})


@bp.route("/api/auctions/settings", methods=["POST"])
def auctions_settings_api():
    data = request.get_json(force=True, silent=True) or {}
    with auction_store.connect() as conn:
        if "target_counties" in data:
            auction_store.set_setting(conn, "target_counties", str(data["target_counties"]).strip())
        if "max_bid_budget" in data:
            try:
                cap = max(100.0, float(data["max_bid_budget"]))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Invalid max_bid_budget"}), 400
            auction_store.set_setting(conn, "max_bid_budget", str(cap))
    return jsonify({"ok": True})


@bp.route("/api/auctions/scan", methods=["POST"])
def auctions_scan_api():
    with auction_store.connect() as conn:
        res = auction_scanner.scan_property_auctions(conn)
    return jsonify({"ok": True, **res})


@bp.route("/api/auctions/autopilot", methods=["POST"])
def auctions_autopilot_api():
    data = request.get_json(force=True, silent=True) or {}
    enabled = bool(data.get("enabled", True))
    with auction_store.connect() as conn:
        auction_store.set_setting(conn, "autopilot_enabled", "1" if enabled else "0")
    if enabled:
        auction_scanner.start_auction_autopilot_thread()
        threading.Thread(
            target=lambda: _run_one_scan_bg(),
            name="el-grande-auction-scan-once",
            daemon=True,
        ).start()
    return jsonify({"ok": True, "enabled": enabled})


def _run_one_scan_bg() -> None:
    try:
        with auction_store.connect() as conn:
            auction_scanner.scan_property_auctions(conn)
    except Exception:
        pass


@bp.route("/api/auctions/export.csv")
def auctions_export_csv():
    with auction_store.connect() as conn:
        lots = auction_store.list_lots(conn, limit=500)
    buf = io.StringIO()
    cols = [
        "id", "title", "county", "state", "auction_type", "property_type",
        "opening_bid", "current_bid", "estimated_arv", "estimated_rehab",
        "monthly_rent_est", "flip_max_bid", "rental_max_bid", "recommended_max_bid",
        "pm_cap_rate_pct", "deal_score", "verdict", "auction_date", "status", "url",
    ]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for lot in lots:
        w.writerow(lot)
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="el-grande-property-auctions.csv"'},
    )
