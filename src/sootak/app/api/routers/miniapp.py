from html import escape
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse


router = APIRouter(tags=["miniapp"])


def _build_nav_link(*, base: str, view: str, transcription_id: str | None) -> str:
    params = {"view": view}
    if transcription_id:
        params["transcription_id"] = transcription_id
    return f"{base}?{urlencode(params)}"


@router.get("/miniapp", response_class=HTMLResponse)
async def miniapp_dashboard(
    view: Literal["history", "billing", "result"] = Query(default="history"),
    transcription_id: str | None = Query(default=None),
    user_id: str | None = Query(default=None),
) -> HTMLResponse:
    safe_user_id = escape(user_id or "guest")
    safe_tid = escape(transcription_id or "none")
    base = "/miniapp"
    history_link = _build_nav_link(base=base, view="history", transcription_id=transcription_id)
    billing_link = _build_nav_link(base=base, view="billing", transcription_id=transcription_id)
    result_link = _build_nav_link(base=base, view="result", transcription_id=transcription_id)

    history_panel = """
<h3>History & Export</h3>
<p>Recent requests and export actions will appear here.</p>
<ul>
  <li>Latest request: {tid}</li>
  <li>Status badge preview: processing/completed/failed</li>
  <li>Planned actions: copy, download, share</li>
</ul>
""".format(tid=safe_tid)
    billing_panel = """
<h3>Billing & Usage</h3>
<p>Management placeholders for usage and plan limits.</p>
<ul>
  <li>Current usage: demo mode</li>
  <li>Quota projection: demo mode</li>
  <li>Payment panel: planned</li>
</ul>
"""
    result_panel = """
<h3>Result Center</h3>
<p>When a transcription is completed, full text and export controls are shown here.</p>
<ul>
  <li>Transcription ID: {tid}</li>
  <li>Availability: poll backend result endpoint</li>
  <li>Actions: copy/download (planned next step)</li>
</ul>
""".format(tid=safe_tid)

    panels = {
        "history": history_panel,
        "billing": billing_panel,
        "result": result_panel,
    }
    body = panels[view]

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sootak Mini App (Demo)</title>
  <style>
    :root {{
      --bg: #f6f8fb;
      --card: #ffffff;
      --ink: #1b2430;
      --muted: #5f6b7a;
      --accent: #0a7ea4;
      --border: #d9e1ec;
    }}
    body {{
      margin: 0;
      font-family: "SF Pro Text", "Segoe UI", sans-serif;
      background: radial-gradient(1200px 500px at 0% -10%, #dff3ff 0%, var(--bg) 60%);
      color: var(--ink);
    }}
    .wrap {{
      max-width: 920px;
      margin: 0 auto;
      padding: 20px;
    }}
    .hero {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 18px;
      box-shadow: 0 10px 24px rgba(23, 35, 52, 0.07);
    }}
    .meta {{
      color: var(--muted);
      font-size: 14px;
    }}
    .tabs {{
      display: flex;
      gap: 8px;
      margin-top: 12px;
      flex-wrap: wrap;
    }}
    .tab {{
      text-decoration: none;
      color: var(--ink);
      background: #eef3f8;
      padding: 8px 12px;
      border-radius: 10px;
      border: 1px solid var(--border);
      font-size: 14px;
    }}
    .tab.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .panel {{
      margin-top: 14px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 16px;
    }}
    li {{ margin: 8px 0; color: var(--muted); }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="hero">
      <h2 style="margin:0 0 6px 0;">Sootak Mini App (Simplified Demo)</h2>
      <div class="meta">user: {safe_user_id} | transcription: {safe_tid}</div>
      <nav class="tabs">
        <a class="tab {"active" if view == "history" else ""}" href="{history_link}">History</a>
        <a class="tab {"active" if view == "billing" else ""}" href="{billing_link}">Billing</a>
        <a class="tab {"active" if view == "result" else ""}" href="{result_link}">Result</a>
      </nav>
    </section>
    <section class="panel">{body}</section>
  </div>
</body>
</html>
"""
    return HTMLResponse(content=html)
