"""Admin panel: EkoRadar boshqaruv konsoli (foydalanuvchilar, murojaatlar, hududlar va AQI)."""

import html
import io
import logging
import mimetypes
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from typing import Literal

from aiogram.exceptions import TelegramForbiddenError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.bot.factory import create_bot
from app.config import get_settings
from app.core.aqi import AQILevel, level_for
from app.core.i18n import t
from app.db.session import get_session_factory
from app.models import (
    AirQualityLog,
    Complaint,
    ComplaintCategory,
    ComplaintDeliveryStatus,
    ComplaintMessage,
    ComplaintStatus,
    District,
    DistrictKind,
    User,
)
from app.services.complaints import (
    build_complaint_telegram_message,
    get_complaint_templates,
    get_template_body,
    normalize_lang,
    normalize_multiline_text,
    record_complaint_message,
    update_complaint_templates,
)

log = logging.getLogger(__name__)

security = HTTPBasic()


def authenticate_admin(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    """HTTP Basic Auth orqali adminni tekshirish."""
    settings = get_settings()
    correct_user = secrets.compare_digest(credentials.username, settings.admin_username)
    correct_pass = secrets.compare_digest(credentials.password, settings.admin_password)
    if not (correct_user and correct_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Noto'g'ri login yoki parol",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


admin_router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(authenticate_admin)],
)


def _format_dt(dt: datetime | None, tz: ZoneInfo) -> str:
    if dt is None:
        return "—"
    try:
        return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return dt.strftime("%Y-%m-%d %H:%M")


def _lang_name(lang: str | None) -> str:
    code = (lang or "uz").lower()
    return {"uz": "O'zbekcha", "ru": "Русский", "en": "English"}.get(code, code.upper())


def _country_label(country: str | None) -> str:
    if not country:
        return ""
    return f", {country}"


def _category_label(category: ComplaintCategory) -> str:
    return {
        ComplaintCategory.BURNING: "Chiqindi / o't yoqish",
        ComplaintCategory.INDUSTRIAL: "Sanoat chiqindisi",
        ComplaintCategory.SMOKE_DUST: "Tutun / chang",
        ComplaintCategory.TRANSPORT: "Transport",
        ComplaintCategory.TREE_CUTTING: "Daraxt kesish",
        ComplaintCategory.OTHER: "Boshqa",
    }.get(category, category.value)


def _category_tone(category: ComplaintCategory) -> str:
    return {
        ComplaintCategory.BURNING: "warn",
        ComplaintCategory.INDUSTRIAL: "danger",
        ComplaintCategory.SMOKE_DUST: "warn",
        ComplaintCategory.TRANSPORT: "info",
        ComplaintCategory.TREE_CUTTING: "ok",
        ComplaintCategory.OTHER: "muted",
    }.get(category, "muted")


def _complaint_status_label(cmp_status: ComplaintStatus) -> str:
    return {
        ComplaintStatus.NEW: "Yangi",
        ComplaintStatus.IN_PROGRESS: "Ko'rib chiqilmoqda",
        ComplaintStatus.RESOLVED: "Hal qilindi",
    }.get(cmp_status, cmp_status.value)


def _complaint_status_tone(cmp_status: ComplaintStatus) -> str:
    return {
        ComplaintStatus.NEW: "danger",
        ComplaintStatus.IN_PROGRESS: "info",
        ComplaintStatus.RESOLVED: "ok",
    }.get(cmp_status, "muted")


def _aqi_meta(aqi: int | None) -> tuple[str, str, int]:
    """AQI uchun matnli daraja, semantik rang klassi va foiz eni."""
    if aqi is None:
        return "Ma'lumot yo'q", "muted", 0
    lvl = level_for(aqi)
    label = {
        AQILevel.GOOD: "Yaxshi",
        AQILevel.MODERATE: "O'rtacha",
        AQILevel.UNHEALTHY: "Zararli",
        AQILevel.DANGEROUS: "Xavfli",
    }[lvl]
    tone = {
        AQILevel.GOOD: "ok",
        AQILevel.MODERATE: "warn",
        AQILevel.UNHEALTHY: "orange",
        AQILevel.DANGEROUS: "danger",
    }[lvl]
    pct = max(6, min(100, round((aqi / 300) * 100)))
    return label, tone, pct


def _render_shell(
    *,
    title: str,
    breadcrumb: str,
    active_nav: str,
    users_count: int,
    pending_complaints: int,
    districts_count: int,
    json_href: str,
    primary_action_html: str,
    body_html: str,
    extra_script: str = "",
) -> str:
    nav_users_cls = "nav-link active" if active_nav == "users" else "nav-link"
    nav_complaints_cls = "nav-link active" if active_nav == "complaints" else "nav-link"
    nav_air_cls = "nav-link active" if active_nav == "air" else "nav-link"

    pending_html = (
        f'<span class="nav-count tone-danger">{pending_complaints}</span>'
        if pending_complaints > 0
        else '<span class="nav-count">0</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="uz">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(title)} — Havo Monitoringi</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Plus+Jakarta+Sans:wght@500;600;700&family=Public+Sans:wght@400;500;600&display=swap" rel="stylesheet">
    <script>
        (function () {{
            try {{
                var saved = localStorage.getItem('er_admin_theme');
                if (saved === 'dark' || (!saved && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)) {{
                    document.documentElement.setAttribute('data-theme', 'dark');
                }}
            }} catch (e) {{}}
        }})();
    </script>
    <style>
        :root {{
            --canvas: #F3F5F3;
            --surface: #FFFFFF;
            --surface-sub: #F8FAF8;
            --surface-hover: #EEF2EE;
            --line: #DDE3DD;
            --line-strong: #C6D0C6;
            --ink: #111915;
            --ink-2: #4A5850;
            --ink-3: #718077;
            --accent: #0F7657;
            --accent-hover: #0B5D44;
            --accent-soft: rgba(15, 118, 87, 0.10);
            --ok: #15803D;
            --warn: #B45309;
            --orange: #C2410C;
            --danger: #B91C1C;
            --info: #0369A1;
            --font-display: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            --font-body: 'Public Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
            --radius: 10px;
            --radius-sm: 7px;
            --sidebar-w: 248px;
            --topbar-h: 58px;
        }}
        [data-theme="dark"] {{
            --canvas: #0C110F;
            --surface: #131A17;
            --surface-sub: #18211D;
            --surface-hover: #1E2924;
            --line: #24312B;
            --line-strong: #32433B;
            --ink: #EDF2EE;
            --ink-2: #A6B5AC;
            --ink-3: #75877D;
            --accent: #22A87E;
            --accent-hover: #2FC092;
            --accent-soft: rgba(34, 168, 126, 0.14);
            --ok: #4ADE80;
            --warn: #FBBF24;
            --orange: #FB923C;
            --danger: #F87171;
            --info: #38BDF8;
        }}

        *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
        html {{ font-size: 15px; -webkit-text-size-adjust: 100%; }}
        body {{
            background: var(--canvas);
            color: var(--ink);
            font-family: var(--font-body);
            line-height: 1.5;
            min-height: 100vh;
            -webkit-font-smoothing: antialiased;
        }}
        [data-theme="dark"] body {{ letter-spacing: 0.008em; }}
        .tabular {{ font-variant-numeric: tabular-nums; font-family: var(--font-mono); }}
        .mono {{ font-family: var(--font-mono); font-variant-numeric: tabular-nums; }}

        a {{ color: inherit; }}
        button, input, select, textarea {{ font: inherit; color: inherit; }}
        :focus-visible {{
            outline: 2px solid var(--accent);
            outline-offset: 2px;
        }}

        /* App Shell */
        .shell {{
            display: flex;
            min-height: 100vh;
        }}
        .sidebar {{
            width: var(--sidebar-w);
            flex-shrink: 0;
            background: var(--surface);
            border-right: 1px solid var(--line);
            display: flex;
            flex-direction: column;
            position: fixed;
            top: 0;
            bottom: 0;
            left: 0;
            z-index: 40;
            transition: transform 200ms cubic-bezier(0.16, 1, 0.3, 1);
        }}
        .sidebar-brand {{
            height: var(--topbar-h);
            padding: 0 20px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            border-bottom: 1px solid var(--line);
        }}
        .brand-mark {{
            display: inline-flex;
            align-items: center;
            gap: 10px;
            text-decoration: none;
            font-family: var(--font-display);
            font-weight: 700;
            font-size: 1.05rem;
            letter-spacing: -0.02em;
            color: var(--ink);
            white-space: nowrap;
        }}
        .brand-mark svg {{
            width: 24px;
            height: 24px;
            color: var(--accent);
            flex-shrink: 0;
        }}
        .sidebar-close {{
            display: none;
            width: 36px;
            height: 36px;
            border: 1px solid var(--line);
            background: transparent;
            border-radius: var(--radius-sm);
            align-items: center;
            justify-content: center;
            cursor: pointer;
        }}

        .sidebar-nav {{
            padding: 18px 12px;
            display: flex;
            flex-direction: column;
            gap: 4px;
            flex: 1;
        }}
        .nav-section-label {{
            font-size: 0.72rem;
            font-weight: 600;
            color: var(--ink-3);
            padding: 0 10px 8px;
        }}
        .nav-link {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 10px;
            min-height: 42px;
            padding: 8px 12px;
            border-radius: var(--radius-sm);
            text-decoration: none;
            font-size: 0.9rem;
            font-weight: 500;
            color: var(--ink-2);
            white-space: nowrap;
            transition: background-color 150ms ease, color 150ms ease;
        }}
        .nav-link:hover {{
            background: var(--surface-hover);
            color: var(--ink);
        }}
        .nav-link.active {{
            background: var(--accent-soft);
            color: var(--accent);
            font-weight: 600;
        }}
        .nav-link-left {{
            display: inline-flex;
            align-items: center;
            gap: 10px;
            min-width: 0;
        }}
        .nav-link svg {{
            width: 17px;
            height: 17px;
            flex-shrink: 0;
        }}
        .nav-count {{
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 0.76rem;
            font-weight: 600;
            color: var(--ink-3);
        }}
        .nav-count.tone-danger {{
            color: var(--danger);
        }}

        .sidebar-foot {{
            padding: 14px 12px;
            border-top: 1px solid var(--line);
            display: flex;
            flex-direction: column;
            gap: 6px;
        }}
        .util-btn {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            width: 100%;
            min-height: 40px;
            padding: 8px 12px;
            border-radius: var(--radius-sm);
            border: 1px solid var(--line);
            background: var(--surface-sub);
            color: var(--ink-2);
            font-size: 0.84rem;
            font-weight: 500;
            text-decoration: none;
            cursor: pointer;
            transition: background-color 150ms ease, border-color 150ms ease;
        }}
        .util-btn:hover {{
            background: var(--surface-hover);
            border-color: var(--line-strong);
            color: var(--ink);
        }}
        .util-btn-left {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
        }}
        .util-btn svg {{ width: 15px; height: 15px; flex-shrink: 0; }}

        .backdrop {{
            display: none;
            position: fixed;
            inset: 0;
            background: rgba(10, 15, 13, 0.45);
            z-index: 35;
        }}
        .backdrop.open {{ display: block; }}

        /* Main Area */
        .main-wrap {{
            margin-left: var(--sidebar-w);
            flex: 1;
            min-width: 0;
            display: flex;
            flex-direction: column;
        }}
        .topbar {{
            height: var(--topbar-h);
            background: var(--surface);
            border-bottom: 1px solid var(--line);
            padding: 0 24px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
            position: sticky;
            top: 0;
            z-index: 20;
        }}
        .topbar-left {{
            display: flex;
            align-items: center;
            gap: 12px;
            min-width: 0;
        }}
        .menu-trigger {{
            display: none;
            width: 44px;
            height: 44px;
            margin-left: -8px;
            border: 1px solid var(--line);
            background: var(--surface);
            border-radius: var(--radius-sm);
            align-items: center;
            justify-content: center;
            cursor: pointer;
            flex-shrink: 0;
        }}
        .menu-trigger svg {{ width: 20px; height: 20px; }}
        .breadcrumb {{
            display: flex;
            align-items: center;
            gap: 8px;
            font-size: 0.88rem;
            color: var(--ink-3);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        .breadcrumb strong {{
            color: var(--ink);
            font-family: var(--font-display);
            font-weight: 600;
        }}
        .topbar-right {{
            display: flex;
            align-items: center;
            gap: 10px;
            flex-shrink: 0;
        }}

        .btn {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            min-height: 40px;
            padding: 8px 16px;
            border-radius: var(--radius-sm);
            border: 1px solid var(--line-strong);
            background: var(--surface);
            color: var(--ink);
            font-size: 0.85rem;
            font-weight: 500;
            text-decoration: none;
            cursor: pointer;
            white-space: nowrap;
            flex-shrink: 0;
            transition: background-color 150ms ease, border-color 150ms ease, transform 120ms ease;
        }}
        .btn:hover {{ background: var(--surface-hover); }}
        .btn:active {{ transform: scale(0.985); }}
        .btn-primary {{
            background: var(--accent);
            border-color: var(--accent);
            color: #FFFFFF;
            font-weight: 600;
        }}
        .btn-primary:hover {{
            background: var(--accent-hover);
            border-color: var(--accent-hover);
        }}
        .btn-sm {{
            min-height: 36px;
            padding: 6px 12px;
            font-size: 0.82rem;
        }}
        .btn svg {{ width: 15px; height: 15px; flex-shrink: 0; }}

        .content {{
            width: 100%;
            max-width: 1440px;
            padding: 24px;
            display: flex;
            flex-direction: column;
            gap: 20px;
        }}

        .page-head {{
            display: flex;
            align-items: flex-end;
            justify-content: space-between;
            gap: 16px;
            flex-wrap: wrap;
        }}
        .page-head h1 {{
            font-family: var(--font-display);
            font-size: clamp(1.35rem, 2.2vw, 1.75rem);
            font-weight: 700;
            letter-spacing: -0.02em;
            line-height: 1.2;
            text-wrap: balance;
        }}
        .page-head p {{
            font-size: 0.9rem;
            color: var(--ink-2);
            margin-top: 4px;
            max-width: 65ch;
        }}
        .page-stamp {{
            font-size: 0.8rem;
            color: var(--ink-3);
            white-space: nowrap;
        }}

        /* Unified Metric Strip (single hairline panel, no nested cards) */
        .metric-strip {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: var(--radius);
            overflow: hidden;
        }}
        .metric-cell {{
            padding: 16px 20px;
            border-right: 1px solid var(--line);
            display: flex;
            flex-direction: column;
            gap: 6px;
        }}
        .metric-cell:last-child {{ border-right: none; }}
        .metric-label {{
            font-size: 0.8rem;
            font-weight: 500;
            color: var(--ink-3);
        }}
        .metric-val {{
            font-family: var(--font-display);
            font-size: 1.65rem;
            font-weight: 700;
            line-height: 1.1;
            font-variant-numeric: tabular-nums;
            letter-spacing: -0.02em;
        }}
        .metric-sub {{
            font-size: 0.78rem;
            color: var(--ink-2);
        }}

        /* Top Cities Strip */
        .geo-strip {{
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: var(--radius);
            padding: 14px 20px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
            flex-wrap: wrap;
        }}
        .geo-strip-title {{
            font-size: 0.8rem;
            font-weight: 600;
            color: var(--ink-3);
            white-space: nowrap;
        }}
        .geo-items {{
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px 18px;
            flex: 1;
        }}
        .geo-item {{
            display: inline-flex;
            align-items: baseline;
            gap: 6px;
            font-size: 0.86rem;
            color: var(--ink);
        }}
        .geo-item strong {{
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 0.82rem;
            color: var(--accent);
        }}

        /* Toolbar & Segmented Controls */
        .panel {{
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: var(--radius);
            overflow: hidden;
        }}
        .toolbar {{
            padding: 14px 16px;
            border-bottom: 1px solid var(--line);
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            flex-wrap: wrap;
        }}
        .search-wrap {{
            position: relative;
            flex: 1;
            min-width: 240px;
            max-width: 420px;
        }}
        .search-wrap svg {{
            position: absolute;
            left: 12px;
            top: 50%;
            transform: translateY(-50%);
            width: 16px;
            height: 16px;
            color: var(--ink-3);
            pointer-events: none;
        }}
        .search-input {{
            width: 100%;
            min-height: 40px;
            padding: 8px 12px 8px 36px;
            border: 1px solid var(--line);
            border-radius: var(--radius-sm);
            background: var(--surface-sub);
            color: var(--ink);
            font-size: 0.88rem;
        }}
        .search-input:focus {{
            border-color: var(--accent);
            background: var(--surface);
            outline: none;
        }}
        .toolbar-filters {{
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
        }}
        .segmented {{
            display: inline-flex;
            align-items: center;
            padding: 3px;
            background: var(--surface-sub);
            border: 1px solid var(--line);
            border-radius: var(--radius-sm);
            gap: 2px;
            flex-wrap: wrap;
        }}
        .seg-btn {{
            min-height: 32px;
            padding: 5px 11px;
            border: none;
            border-radius: 5px;
            background: transparent;
            color: var(--ink-2);
            font-size: 0.82rem;
            font-weight: 500;
            cursor: pointer;
            white-space: nowrap;
            transition: background-color 140ms ease, color 140ms ease;
        }}
        .seg-btn:hover {{ color: var(--ink); }}
        .seg-btn.active {{
            background: var(--surface);
            color: var(--ink);
            font-weight: 600;
            box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
        }}
        .select-ctrl {{
            min-height: 40px;
            padding: 7px 12px;
            border: 1px solid var(--line);
            border-radius: var(--radius-sm);
            background: var(--surface-sub);
            color: var(--ink);
            font-size: 0.84rem;
            cursor: pointer;
        }}

        /* Data Table */
        .table-scroll {{
            width: 100%;
            overflow-x: auto;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            text-align: left;
            font-size: 0.86rem;
        }}
        thead th {{
            padding: 11px 16px;
            font-size: 0.76rem;
            font-weight: 600;
            color: var(--ink-3);
            background: var(--surface-sub);
            border-bottom: 1px solid var(--line);
            white-space: nowrap;
        }}
        tbody td {{
            padding: 12px 16px;
            border-bottom: 1px solid var(--line);
            vertical-align: top;
            color: var(--ink);
        }}
        tbody tr:last-child td {{ border-bottom: none; }}
        tbody tr:hover {{ background: var(--surface-hover); }}

        .cell-primary {{
            font-weight: 600;
            color: var(--ink);
            line-height: 1.35;
        }}
        .cell-meta {{
            margin-top: 2px;
            font-size: 0.78rem;
            color: var(--ink-2);
            display: flex;
            align-items: center;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .link-clean {{
            color: var(--accent);
            text-decoration: none;
            font-weight: 500;
        }}
        .link-clean:hover {{ text-decoration: underline; }}

        /* Unboxed semantic text indicators (no pills!) */
        .state-text {{
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 0.84rem;
            font-weight: 600;
            white-space: nowrap;
        }}
        .state-ok {{ color: var(--ok); }}
        .state-warn {{ color: var(--warn); }}
        .state-orange {{ color: var(--orange); }}
        .state-danger {{ color: var(--danger); }}
        .state-info {{ color: var(--info); }}
        .state-muted {{ color: var(--ink-3); font-weight: 500; }}

        .aqi-meter {{
            display: flex;
            align-items: center;
            gap: 10px;
            min-width: 148px;
        }}
        .aqi-track {{
            flex: 1;
            height: 6px;
            border-radius: 3px;
            background: var(--surface-hover);
            overflow: hidden;
            min-width: 54px;
        }}
        .aqi-fill {{ height: 100%; border-radius: 3px; }}
        .aqi-fill.ok {{ background: var(--ok); }}
        .aqi-fill.warn {{ background: var(--warn); }}
        .aqi-fill.orange {{ background: var(--orange); }}
        .aqi-fill.danger {{ background: var(--danger); }}
        .aqi-fill.muted {{ background: var(--line-strong); }}

        .user-head-line {{
            display: inline-flex;
            align-items: center;
            gap: 7px;
        }}
        .blocked-dot {{
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: var(--danger);
            flex-shrink: 0;
            display: inline-block;
        }}

        /* Complaint Inline Dispatch Form */
        .dispatch-box {{
            display: flex;
            flex-direction: column;
            gap: 8px;
            min-width: 270px;
        }}
        .dispatch-textarea {{
            width: 100%;
            min-height: 74px;
            padding: 8px 10px;
            border: 1px solid var(--line);
            border-radius: var(--radius-sm);
            background: var(--surface-sub);
            color: var(--ink);
            font: inherit;
            font-size: 0.82rem;
            line-height: 1.45;
            resize: vertical;
            white-space: pre-wrap;
        }}
        .dispatch-textarea:focus {{
            border-color: var(--accent);
            background: var(--surface);
            outline: none;
        }}
        .dispatch-row {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            flex-wrap: wrap;
        }}
        .dispatch-actions {{
            display: inline-flex;
            align-items: center;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .check-lbl {{
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 0.78rem;
            color: var(--ink-2);
            cursor: pointer;
            min-height: 32px;
        }}
        .save-msg {{
            font-size: 0.76rem;
            min-height: 16px;
            font-weight: 500;
        }}

        .panel-foot {{
            padding: 12px 16px;
            border-top: 1px solid var(--line);
            background: var(--surface-sub);
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            flex-wrap: wrap;
            font-size: 0.82rem;
            color: var(--ink-2);
        }}

        .empty-box {{
            padding: 48px 20px;
            text-align: center;
            color: var(--ink-2);
        }}
        .empty-box h3 {{
            font-family: var(--font-display);
            font-size: 1rem;
            color: var(--ink);
            margin-bottom: 4px;
        }}
        .empty-box p {{
            font-size: 0.86rem;
            color: var(--ink-3);
        }}

        /* Lightbox Modal */
        .modal {{
            position: fixed;
            inset: 0;
            background: rgba(10, 15, 13, 0.72);
            display: none;
            align-items: center;
            justify-content: center;
            padding: 16px;
            z-index: 60;
        }}
        .modal.open {{ display: flex; }}
        .modal-card {{
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: var(--radius);
            max-width: 720px;
            width: 100%;
            padding: 16px;
        }}
        .modal-card.modal-wide {{
            max-width: 780px;
        }}
        .modal-head {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            padding-bottom: 12px;
            border-bottom: 1px solid var(--line);
        }}
        .modal-body {{
            padding-top: 12px;
            text-align: center;
        }}
        .modal-body.modal-body-left {{
            text-align: left;
            max-height: 70vh;
            overflow-y: auto;
        }}
        .modal-foot {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            padding-top: 14px;
            margin-top: 14px;
            border-top: 1px solid var(--line);
            flex-wrap: wrap;
        }}
        .history-list {{
            display: flex;
            flex-direction: column;
            gap: 10px;
        }}
        .history-item {{
            padding: 12px 14px;
            border: 1px solid var(--line);
            border-radius: var(--radius-sm);
            background: var(--surface-sub);
        }}
        .history-meta {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            flex-wrap: wrap;
            font-size: 0.78rem;
            color: var(--ink-2);
            margin-bottom: 8px;
        }}
        .history-meta-left {{
            display: inline-flex;
            align-items: center;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .history-text {{
            font-size: 0.86rem;
            color: var(--ink);
            white-space: pre-wrap;
            word-break: break-word;
            line-height: 1.5;
        }}
        .tpl-group {{
            display: flex;
            flex-direction: column;
            gap: 14px;
            margin-top: 14px;
        }}
        .tpl-field {{
            display: flex;
            flex-direction: column;
            gap: 6px;
        }}
        .tpl-field label {{
            font-size: 0.82rem;
            font-weight: 600;
            color: var(--ink);
        }}
        .modal-body img {{
            max-width: 100%;
            max-height: 74vh;
            border-radius: var(--radius-sm);
            border: 1px solid var(--line);
        }}
        .photo-fallback {{
            display: none;
            padding: 36px 16px;
            border: 1px dashed var(--line-strong);
            border-radius: var(--radius-sm);
            color: var(--ink-2);
            font-size: 0.88rem;
        }}

        /* Tablet & Mobile Responsiveness */
        @media (max-width: 1024px) {{
            .sidebar {{
                transform: translateX(-100%);
            }}
            .sidebar.open {{
                transform: translateX(0);
            }}
            .sidebar-close {{
                display: inline-flex;
            }}
            .main-wrap {{
                margin-left: 0;
            }}
            .menu-trigger {{
                display: inline-flex;
            }}
            .metric-strip {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}
            .metric-cell:nth-child(2) {{ border-right: none; }}
            .metric-cell:nth-child(1),
            .metric-cell:nth-child(2) {{ border-bottom: 1px solid var(--line); }}
        }}

        @media (max-width: 768px) {{
            .topbar {{ padding: 0 16px; }}
            .content {{ padding: 16px; gap: 16px; }}
            .toolbar {{ flex-direction: column; align-items: stretch; }}
            .search-wrap {{ max-width: none; min-width: 0; }}
            .toolbar-filters {{ width: 100%; }}
            .segmented {{ width: 100%; }}
            .seg-btn {{ flex: 1; text-align: center; min-height: 38px; }}
            .select-ctrl {{ width: 100%; min-height: 44px; }}
            .btn {{ min-height: 44px; }}

            /* Responsive stacked card rows on mobile */
            table.responsive-table thead {{ display: none; }}
            table.responsive-table,
            table.responsive-table tbody,
            table.responsive-table tr,
            table.responsive-table td {{
                display: block;
                width: 100%;
            }}
            table.responsive-table tbody tr {{
                padding: 14px 16px;
                border-bottom: 1px solid var(--line);
            }}
            table.responsive-table tbody tr:last-child {{ border-bottom: none; }}
            table.responsive-table tbody td {{
                border-bottom: none;
                padding: 6px 0;
                display: flex;
                justify-content: space-between;
                align-items: flex-start;
                gap: 12px;
                text-align: right;
            }}
            table.responsive-table tbody td[data-label]::before {{
                content: attr(data-label);
                font-size: 0.76rem;
                font-weight: 600;
                color: var(--ink-3);
                text-align: left;
                flex-shrink: 0;
                padding-top: 2px;
            }}
            table.responsive-table tbody td.cell-block {{
                display: block;
                text-align: left;
            }}
            table.responsive-table tbody td.cell-block::before {{
                display: block;
                margin-bottom: 6px;
            }}
            .cell-meta {{ justify-content: flex-end; }}
            .user-head-line {{ justify-content: flex-end; }}
            .dispatch-box {{ min-width: 0; width: 100%; }}
            .dispatch-textarea {{ min-height: 88px; }}
            .aqi-meter {{ min-width: 140px; }}
        }}

        @media (prefers-reduced-motion: reduce) {{
            *, *::before, *::after {{ transition: none !important; animation: none !important; }}
        }}
    </style>
</head>
<body>
    <div class="shell">
        <div id="navBackdrop" class="backdrop" onclick="closeSidebar()"></div>

        <aside id="sidebar" class="sidebar" aria-label="Asosiy navigatsiya">
            <div class="sidebar-brand">
                <a href="/admin" class="brand-mark">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                        <circle cx="12" cy="12" r="9" opacity="0.35"/>
                        <circle cx="12" cy="12" r="5" opacity="0.65"/>
                        <circle cx="12" cy="12" r="1.8" fill="currentColor"/>
                    </svg>
                    <span>EkoRadar</span>
                </a>
                <button type="button" class="sidebar-close" onclick="closeSidebar()" aria-label="Menyuni yopish">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 6 6 18M6 6l12 12"/></svg>
                </button>
            </div>

            <nav class="sidebar-nav">
                <div class="nav-section-label">Boshqaruv</div>
                <a href="/admin" class="{nav_users_cls}">
                    <span class="nav-link-left">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
                        <span>Foydalanuvchilar</span>
                    </span>
                    <span class="nav-count">{users_count}</span>
                </a>
                <a href="/admin/complaints" class="{nav_complaints_cls}">
                    <span class="nav-link-left">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M12 9v4"/><path d="M12 17h.01"/><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/></svg>
                        <span>Murojaatlar</span>
                    </span>
                    {pending_html}
                </a>
                <a href="/admin/air" class="{nav_air_cls}">
                    <span class="nav-link-left">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M17.7 7.7a2.5 2.5 0 1 1 1.8 4.3H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/><path d="M12.6 19.4A2 2 0 1 0 14 16H2"/></svg>
                        <span>Hududlar va AQI</span>
                    </span>
                    <span class="nav-count">{districts_count}</span>
                </a>
            </nav>

            <div class="sidebar-foot">
                <button type="button" id="themeToggleBtn" class="util-btn" onclick="toggleTheme()">
                    <span class="util-btn-left">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>
                        <span id="themeLabel">Tungi rejim</span>
                    </span>
                </button>
                <a href="{html.escape(json_href)}" target="_blank" class="util-btn">
                    <span class="util-btn-left">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
                        <span>JSON ma'lumot</span>
                    </span>
                </a>
            </div>
        </aside>

        <div class="main-wrap">
            <header class="topbar">
                <div class="topbar-left">
                    <button type="button" class="menu-trigger" onclick="openSidebar()" aria-label="Menyuni ochish">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
                    </button>
                    <div class="breadcrumb">
                        <span>Havo Monitoringi</span>
                        <span aria-hidden="true">/</span>
                        <strong>{html.escape(breadcrumb)}</strong>
                    </div>
                </div>
                <div class="topbar-right">
                    {primary_action_html}
                </div>
            </header>

            <main class="content">
                {body_html}
            </main>
        </div>
    </div>

    <script>
        function openSidebar() {{
            document.getElementById('sidebar').classList.add('open');
            document.getElementById('navBackdrop').classList.add('open');
        }}
        function closeSidebar() {{
            document.getElementById('sidebar').classList.remove('open');
            document.getElementById('navBackdrop').classList.remove('open');
        }}
        function syncThemeLabel() {{
            var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
            var lbl = document.getElementById('themeLabel');
            if (lbl) lbl.textContent = isDark ? 'Kunduzgi rejim' : 'Tungi rejim';
        }}
        function toggleTheme() {{
            var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
            var next = isDark ? 'light' : 'dark';
            if (next === 'dark') {{
                document.documentElement.setAttribute('data-theme', 'dark');
            }} else {{
                document.documentElement.removeAttribute('data-theme');
            }}
            try {{ localStorage.setItem('er_admin_theme', next); }} catch (e) {{}}
            syncThemeLabel();
        }}
        document.addEventListener('keydown', function (e) {{
            if (e.key === 'Escape') closeSidebar();
        }});
        syncThemeLabel();
    </script>
    {extra_script}
</body>
</html>"""


def _render_admin_html(
    users: list[User],
    tz: ZoneInfo,
    *,
    pending_complaints: int = 0,
    districts_count: int = 0,
) -> str:
    total_users = len(users)
    active_users = sum(1 for u in users if u.is_active)
    alert_users = sum(1 for u in users if u.alert_enabled)
    digest_users = sum(1 for u in users if u.daily_digest)
    with_loc_users = sum(1 for u in users if (u.district_id or u.home_district_id))

    city_counter: Counter[str] = Counter()
    for u in users:
        d = u.district or u.home_district
        if d:
            c_tag = f" ({d.country})" if d.country else ""
            city_counter[f"{d.name_uz}{c_tag}"] += 1

    top_cities = city_counter.most_common(6)
    top_cities_html = (
        "".join(
            f'<span class="geo-item"><span>{html.escape(name)}</span><strong>{count}</strong></span>'
            for name, count in top_cities
        )
        if top_cities
        else '<span class="cell-meta">Hozircha hudud tanlanmagan</span>'
    )

    rows_html: list[str] = []
    for idx, u in enumerate(users, 1):
        u_username = getattr(u, "username", None)
        u_fullname = getattr(u, "full_name", None)
        display_name = u_fullname or (f"@{u_username}" if u_username else f"Foydalanuvchi #{u.telegram_id}")
        tg_url = f"https://t.me/{u_username}" if u_username else f"tg://user?id={u.telegram_id}"
        tg_handle = f"@{u_username}" if u_username else f"ID {u.telegram_id}"

        cur_display = f"{u.district.name_uz}{_country_label(u.district.country)}" if u.district else "Tanlanmagan"
        home_display = f"{u.home_district.name_uz}{_country_label(u.home_district.country)}" if u.home_district else "Belgilanmagan"

        saved_names: list[str] = []
        saved_search: list[str] = []
        for loc in (getattr(u, "saved_locations", []) or []):
            d = loc.district
            if not d:
                continue
            prefix = "Uy: " if loc.is_home else ""
            saved_names.append(f"{prefix}{d.name_uz}")
            saved_search.append(d.name_uz.lower())
            if d.country:
                saved_search.append(d.country.lower())
        saved_text = ", ".join(saved_names) if saved_names else "—"

        lang_txt = _lang_name(u.language)
        tz_str = u.timezone or "auto"
        created_str = _format_dt(u.created_at, tz)

        alert_txt = "Ogohlantirish: Yoqilgan" if u.alert_enabled else "Ogohlantirish: O'chirilgan"
        digest_txt = f"Dayjest: {u.digest_time or '07:00'}" if u.daily_digest else "Dayjest: O'chirilgan"
        status_cls = "state-ok" if u.is_active else "state-danger"
        status_txt = "Faol" if u.is_active else "Bloklagan"

        search_blob = (
            f"{u.telegram_id} {u_username or ''} {u_fullname or ''} "
            f"{cur_display.lower()} {home_display.lower()} {' '.join(saved_search)} {tz_str.lower()}"
        )

        rows_html.append(f"""
        <tr data-status="{'active' if u.is_active else 'inactive'}"
            data-lang="{html.escape(u.language or 'uz')}"
            data-alert="{'yes' if u.alert_enabled else 'no'}"
            data-digest="{'yes' if u.daily_digest else 'no'}"
            data-search="{html.escape(search_blob)}"
            data-csv="{html.escape(f'{u.telegram_id}|{display_name}|{u_username or ""}|{u.language}|{cur_display}|{home_display}|{tz_str}|{u.alert_enabled}|{u.digest_time if u.daily_digest else "off"}|{status_txt}|{created_str}')}">
            <td data-label="#">
                <span class="tabular" style="color:var(--ink-3);">{idx}</span>
            </td>
            <td data-label="Foydalanuvchi">
                <div class="cell-primary">{html.escape(display_name)}</div>
                <div class="cell-meta">
                    <a href="{tg_url}" target="_blank" class="link-clean mono">{html.escape(tg_handle)}</a>
                    <span aria-hidden="true">·</span>
                    <span class="mono">{u.telegram_id}</span>
                </div>
            </td>
            <td data-label="Til va mintaqa">
                <div>{html.escape(lang_txt)}</div>
                <div class="cell-meta mono">{html.escape(tz_str)}</div>
            </td>
            <td data-label="Hududlar">
                <div>{html.escape(cur_display)}</div>
                <div class="cell-meta">Uy: {html.escape(home_display)}</div>
            </td>
            <td data-label="Saqlangan joylar">
                <span style="color:var(--ink-2);">{html.escape(saved_text)}</span>
            </td>
            <td data-label="Bildirishnomalar">
                <div class="{'state-ok' if u.alert_enabled else 'state-muted'}" style="font-size:0.82rem;font-weight:600;">{alert_txt}</div>
                <div class="cell-meta tabular">{html.escape(digest_txt)}</div>
            </td>
            <td data-label="Holat">
                <span class="state-text {status_cls}">{status_txt}</span>
            </td>
            <td data-label="Qo'shilgan">
                <span class="tabular" style="color:var(--ink-2);font-size:0.8rem;white-space:nowrap;">{created_str}</span>
            </td>
        </tr>
        """)

    tbody_html = "".join(rows_html) if rows_html else """
        <tr>
            <td colspan="8" class="cell-block">
                <div class="empty-box">
                    <h3>Hozircha foydalanuvchilar yo'q</h3>
                    <p>Botga /start yuborgan foydalanuvchilar avtomatik shu jadvalda ko'rinadi.</p>
                </div>
            </td>
        </tr>
    """

    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M")
    body_html = f"""
        <div class="page-head">
            <div>
                <h1>Foydalanuvchilar</h1>
                <p>Telegram bot va Mini App orqali ro'yxatdan o'tgan barcha foydalanuvchilar, ularning hududlari va xabarnoma sozlamalari.</p>
            </div>
            <div class="page-stamp tabular">Yangilangan: {now_str}</div>
        </div>

        <section class="metric-strip" aria-label="Asosiy ko'rsatkichlar">
            <div class="metric-cell">
                <span class="metric-label">Jami foydalanuvchilar</span>
                <span class="metric-val">{total_users}</span>
                <span class="metric-sub tabular">Hudud tanlagan: {with_loc_users}</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Faol bot obunachilari</span>
                <span class="metric-val" style="color:var(--ok);">{active_users}</span>
                <span class="metric-sub tabular">Bloklagan: {total_users - active_users}</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Xavfli havo xabari</span>
                <span class="metric-val" style="color:var(--accent);">{alert_users}</span>
                <span class="metric-sub">Avtomatik AQI ogohlantirish</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Ertalabki dayjest</span>
                <span class="metric-val" style="color:var(--info);">{digest_users}</span>
                <span class="metric-sub">Kundalik ob-havo xabarnomasi</span>
            </div>
        </section>

        <section class="geo-strip" aria-label="Top shaharlar">
            <span class="geo-strip-title">Eng ko'p tanlangan hududlar</span>
            <div class="geo-items">{top_cities_html}</div>
        </section>

        <section class="panel" aria-label="Foydalanuvchilar ro'yxati">
            <div class="toolbar">
                <div class="search-wrap">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
                    <input id="userSearch" class="search-input" type="search" placeholder="Telegram ID, ism, @username yoki hudud..." oninput="filterUsers()">
                </div>
                <div class="toolbar-filters">
                    <div class="segmented" role="group" aria-label="Holat bo'yicha filtr">
                        <button type="button" class="seg-btn active" data-val="all" onclick="setUserStatus('all', this)">Barchasi</button>
                        <button type="button" class="seg-btn" data-val="active" onclick="setUserStatus('active', this)">Faol</button>
                        <button type="button" class="seg-btn" data-val="inactive" onclick="setUserStatus('inactive', this)">Bloklagan</button>
                    </div>
                    <select id="userLang" class="select-ctrl" onchange="filterUsers()" aria-label="Til bo'yicha filtr">
                        <option value="all">Til: Barchasi</option>
                        <option value="uz">O'zbekcha</option>
                        <option value="ru">Русский</option>
                        <option value="en">English</option>
                    </select>
                    <button type="button" class="btn btn-sm" onclick="exportUsersCsv()">CSV yuklash</button>
                </div>
            </div>

            <div class="table-scroll">
                <table class="responsive-table">
                    <thead>
                        <tr>
                            <th>#</th>
                            <th>Foydalanuvchi</th>
                            <th>Til va mintaqa</th>
                            <th>Joriy / Uy hududi</th>
                            <th>Saqlangan joylar</th>
                            <th>Bildirishnomalar</th>
                            <th>Holat</th>
                            <th>Qo'shilgan</th>
                        </tr>
                    </thead>
                    <tbody id="usersBody">
                        {tbody_html}
                    </tbody>
                </table>
            </div>

            <div class="panel-foot">
                <span>Ko'rsatilmoqda: <strong id="usersVisible" class="tabular">{total_users}</strong> / <span class="tabular">{total_users}</span></span>
                <span class="tabular">Oxirgi yuklash: {datetime.now(tz).strftime("%H:%M:%S")}</span>
            </div>
        </section>
    """

    extra_script = """<script>
        var userStatusFilter = 'all';
        function setUserStatus(val, btn) {
            userStatusFilter = val;
            btn.parentElement.querySelectorAll('.seg-btn').forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            filterUsers();
        }
        function filterUsers() {
            var q = (document.getElementById('userSearch').value || '').toLowerCase().trim();
            var lang = document.getElementById('userLang').value;
            var rows = document.querySelectorAll('#usersBody tr[data-search]');
            var visible = 0;
            rows.forEach(function (row) {
                var okQ = !q || (row.getAttribute('data-search') || '').indexOf(q) !== -1;
                var okS = userStatusFilter === 'all' || row.getAttribute('data-status') === userStatusFilter;
                var okL = lang === 'all' || row.getAttribute('data-lang') === lang;
                var show = okQ && okS && okL;
                row.style.display = show ? '' : 'none';
                if (show) visible++;
            });
            document.getElementById('usersVisible').textContent = visible;
        }
        function exportUsersCsv() {
            var rows = document.querySelectorAll('#usersBody tr[data-csv]');
            var lines = ['telegram_id,name,username,language,current_district,home_district,timezone,alert_enabled,digest,status,created_at'];
            rows.forEach(function (row) {
                if (row.style.display === 'none') return;
                var cols = (row.getAttribute('data-csv') || '').split('|').map(function (v) {
                    return '"' + String(v).replace(/"/g, '""') + '"';
                });
                lines.push(cols.join(','));
            });
            var blob = new Blob([lines.join('\\n')], { type: 'text/csv;charset=utf-8;' });
            var url = URL.createObjectURL(blob);
            var a = document.createElement('a');
            a.href = url;
            a.download = 'ekoradar-users.csv';
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(url);
        }
    </script>"""

    primary_action = (
        '<button type="button" class="btn btn-primary" onclick="location.reload()">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>'
        '<span>Yangilash</span>'
        '</button>'
    )

    return _render_shell(
        title="Foydalanuvchilar",
        breadcrumb="Foydalanuvchilar",
        active_nav="users",
        users_count=total_users,
        pending_complaints=pending_complaints,
        districts_count=districts_count,
        json_href="/admin/api/users",
        primary_action_html=primary_action,
        body_html=body_html,
        extra_script=extra_script,
    )


def _render_complaints_html(
    complaints: list[Complaint],
    tz: ZoneInfo,
    *,
    users_count: int = 0,
    districts_count: int = 0,
) -> str:
    total = len(complaints)
    new_count = sum(1 for c in complaints if c.status == ComplaintStatus.NEW)
    in_progress_count = sum(1 for c in complaints if c.status == ComplaintStatus.IN_PROGRESS)
    resolved_count = sum(1 for c in complaints if c.status == ComplaintStatus.RESOLVED)
    pending_count = new_count + in_progress_count

    rows_html: list[str] = []
    for c in complaints:
        u = c.user
        if u:
            tg_url = f"https://t.me/{u.username}" if u.username else f"tg://user?id={u.telegram_id}"
            display_name = u.full_name or (f"@{u.username}" if u.username else f"ID {u.telegram_id}")
            tg_sub = f"@{u.username}" if u.username else f"ID {u.telegram_id}"
            lang_txt = _lang_name(u.language)
            is_blocked = not u.is_active
            blocked_dot = (
                '<span class="blocked-dot" title="Foydalanuvchi botni bloklagan" aria-hidden="true"></span>'
                if is_blocked
                else ""
            )
            blocked_meta = (
                '<span aria-hidden="true">·</span>'
                '<span class="state-danger blocked-lbl" style="font-weight:600;">Bloklagan</span>'
                if is_blocked
                else ""
            )
            user_cell = (
                f'<div id="cmp-user-{c.id}" data-blocked="{"1" if is_blocked else "0"}">'
                f'<div class="cell-primary user-head-line">{blocked_dot}<span>{html.escape(display_name)}</span></div>'
                f'<div class="cell-meta">'
                f'<a href="{tg_url}" target="_blank" class="link-clean mono">{html.escape(tg_sub)}</a>'
                f'<span aria-hidden="true">·</span>'
                f'<span>Til: <strong>{html.escape(lang_txt)}</strong></span>'
                f'{blocked_meta}'
                f'</div>'
                f'</div>'
            )
        else:
            user_cell = '<span class="state-muted">Anonim</span>'

        dist_name = c.district.name_uz if c.district else "Aniqlanmagan"
        map_url = f"https://maps.google.com/?q={c.lat:.6f},{c.lon:.6f}"
        loc_type = "Taxminiy markaz" if c.location_is_approx else "Aniq koordinata"

        has_photo = bool(c.photo_path or c.photo_file_id)
        photo_btn = (
            f'<button type="button" class="btn btn-sm" style="margin-top:8px;" onclick="openPhotoModal(\'/admin/complaints/{c.id}/photo\', {c.id})">Rasmni ochish</button>'
            if has_photo
            else ""
        )

        cat_label = _category_label(c.category)
        cat_tone = _category_tone(c.category)
        created_str = _format_dt(c.created_at, tz)
        note_val = html.escape(c.admin_note or "")
        msg_count = len(getattr(c, "messages", []) or [])

        sel_new = "selected" if c.status == ComplaintStatus.NEW else ""
        sel_prog = "selected" if c.status == ComplaintStatus.IN_PROGRESS else ""
        sel_res = "selected" if c.status == ComplaintStatus.RESOLVED else ""

        search_blob = (
            f"{c.id} {dist_name.lower()} {c.text.lower()} {(c.admin_note or '').lower()} "
            f"{u.telegram_id if u else ''} {(u.username or '').lower() if u else ''} "
            f"{(u.full_name or '').lower() if u else ''} {(u.language or '').lower() if u else ''}"
        )

        rows_html.append(f"""
        <tr data-status="{c.status.value}" data-category="{c.category.value}" data-search="{html.escape(search_blob)}">
            <td data-label="ID va sana">
                <div class="cell-primary tabular">#{c.id}</div>
                <div class="cell-meta tabular">{created_str}</div>
            </td>
            <td data-label="Foydalanuvchi">{user_cell}</td>
            <td data-label="Hudud va nuqta">
                <div>{html.escape(dist_name)}</div>
                <div class="cell-meta">
                    <a href="{map_url}" target="_blank" class="link-clean mono">{c.lat:.4f}, {c.lon:.4f}</a>
                    <span aria-hidden="true">·</span>
                    <span>{loc_type}</span>
                </div>
            </td>
            <td data-label="Turi va tavsif" class="cell-block">
                <div class="state-text state-{cat_tone}" style="margin-bottom:4px;">{html.escape(cat_label)}</div>
                <div style="color:var(--ink);font-size:0.86rem;max-width:340px;white-space:pre-wrap;word-break:break-word;">{html.escape(c.text)}</div>
                {photo_btn}
            </td>
            <td data-label="Boshqaruv" class="cell-block">
                <div class="dispatch-box">
                    <select id="status-{c.id}" class="select-ctrl" style="min-height:36px;padding:6px 10px;font-size:0.82rem;">
                        <option value="new" {sel_new}>Yangi</option>
                        <option value="in_progress" {sel_prog}>Ko'rib chiqilmoqda</option>
                        <option value="resolved" {sel_res}>Hal qilindi</option>
                    </select>
                    <textarea id="note-{c.id}" class="dispatch-textarea" rows="3" placeholder="Admin izohi (bo'sh bo'lsa default xabar yuboriladi)...">{note_val}</textarea>
                    <div class="dispatch-row">
                        <label class="check-lbl">
                            <input type="checkbox" id="notify-{c.id}" checked> Xabar yuborish
                        </label>
                        <div class="dispatch-actions">
                            <button type="button" id="history-btn-{c.id}" class="btn btn-sm" onclick="openHistoryModal({c.id})">Tarix ({msg_count})</button>
                            <button type="button" class="btn btn-primary btn-sm" onclick="saveComplaint({c.id}, this)">Saqlash</button>
                        </div>
                    </div>
                    <div id="msg-{c.id}" class="save-msg"></div>
                </div>
            </td>
        </tr>
        """)

    tbody_html = "".join(rows_html) if rows_html else """
        <tr>
            <td colspan="5" class="cell-block">
                <div class="empty-box">
                    <h3>Hozircha murojaatlar yo'q</h3>
                    <p>Bot orqali yuborilgan ekologik murojaatlar shu yerda ko'rinadi va holatini yangilash mumkin bo'ladi.</p>
                </div>
            </td>
        </tr>
    """

    body_html = f"""
        <div class="page-head">
            <div>
                <h1>Murojaatlar</h1>
                <p>Fuqarolardan kelgan ekologik murojaatlarni ko'rib chiqish, xaritada tekshirish va foydalanuvchiga javob qaytarish.</p>
            </div>
            <div class="page-stamp tabular">Yangilangan: {datetime.now(tz).strftime("%Y-%m-%d %H:%M")}</div>
        </div>

        <section class="metric-strip" aria-label="Murojaatlar statistikasi">
            <div class="metric-cell">
                <span class="metric-label">Jami murojaatlar</span>
                <span class="metric-val" id="metricTotal">{total}</span>
                <span class="metric-sub">Barcha qabul qilinganlar</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Yangi</span>
                <span class="metric-val" id="metricNew" style="color:var(--danger);">{new_count}</span>
                <span class="metric-sub">Ko'rib chiqish kutilmoqda</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Ko'rib chiqilmoqda</span>
                <span class="metric-val" id="metricProg" style="color:var(--info);">{in_progress_count}</span>
                <span class="metric-sub">Mas'ul jarayonda</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Hal qilindi</span>
                <span class="metric-val" id="metricRes" style="color:var(--ok);">{resolved_count}</span>
                <span class="metric-sub">Yopilgan murojaatlar</span>
            </div>
        </section>

        <section class="panel" aria-label="Murojaatlar jadvali">
            <div class="toolbar">
                <div class="search-wrap">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
                    <input id="cmpSearch" class="search-input" type="search" placeholder="ID, foydalanuvchi, til, hudud yoki matn..." oninput="filterComplaints()">
                </div>
                <div class="toolbar-filters">
                    <div class="segmented" role="group" aria-label="Holat bo'yicha filtr">
                        <button type="button" class="seg-btn active" onclick="setCmpStatus('all', this)">Barchasi</button>
                        <button type="button" class="seg-btn" onclick="setCmpStatus('new', this)">Yangi</button>
                        <button type="button" class="seg-btn" onclick="setCmpStatus('in_progress', this)">Jarayonda</button>
                        <button type="button" class="seg-btn" onclick="setCmpStatus('resolved', this)">Hal qilindi</button>
                    </div>
                    <select id="cmpCategory" class="select-ctrl" onchange="filterComplaints()" aria-label="Kategoriya bo'yicha filtr">
                        <option value="all">Turi: Barchasi</option>
                        <option value="burning">Chiqindi / o't yoqish</option>
                        <option value="industrial">Sanoat chiqindisi</option>
                        <option value="smoke_dust">Tutun / chang</option>
                        <option value="transport">Transport</option>
                        <option value="tree_cutting">Daraxt kesish</option>
                        <option value="other">Boshqa</option>
                    </select>
                    <button type="button" class="btn btn-sm" onclick="openTemplatesModal()">Default xabarlar</button>
                </div>
            </div>

            <div class="table-scroll">
                <table class="responsive-table">
                    <thead>
                        <tr>
                            <th>ID va sana</th>
                            <th>Foydalanuvchi</th>
                            <th>Hudud va nuqta</th>
                            <th>Turi va tavsif</th>
                            <th>Holat va javob</th>
                        </tr>
                    </thead>
                    <tbody id="complaintsBody">
                        {tbody_html}
                    </tbody>
                </table>
            </div>

            <div class="panel-foot">
                <span>Ko'rsatilmoqda: <strong id="cmpVisible" class="tabular">{total}</strong> / <span class="tabular">{total}</span></span>
                <span class="tabular">Oxirgi yuklash: {datetime.now(tz).strftime("%H:%M:%S")}</span>
            </div>
        </section>

        <div id="photoModal" class="modal" onclick="if (event.target.id === 'photoModal') closePhotoModal()">
            <div class="modal-card">
                <div class="modal-head">
                    <strong id="photoModalTitle">Murojaat rasmi</strong>
                    <button type="button" class="btn btn-sm" onclick="closePhotoModal()">Yopish</button>
                </div>
                <div class="modal-body">
                    <img id="photoModalImg" src="" alt="Murojaat rasmi" referrerpolicy="no-referrer" onload="onPhotoLoaded()" onerror="onPhotoError()">
                    <div id="photoFallback" class="photo-fallback">Rasmni yuklab bo'lmadi yoki Telegram serverida muddati tugagan.</div>
                </div>
            </div>
        </div>

        <div id="historyModal" class="modal" onclick="if (event.target.id === 'historyModal') closeHistoryModal()">
            <div class="modal-card modal-wide">
                <div class="modal-head">
                    <strong id="historyModalTitle">Yuborilgan xabarlar tarixi</strong>
                    <button type="button" class="btn btn-sm" onclick="closeHistoryModal()">Yopish</button>
                </div>
                <div class="modal-body modal-body-left" id="historyModalBody">
                    <div class="state-muted">Yuklanmoqda...</div>
                </div>
            </div>
        </div>

        <div id="templatesModal" class="modal" onclick="if (event.target.id === 'templatesModal') closeTemplatesModal()">
            <div class="modal-card modal-wide">
                <div class="modal-head">
                    <strong>Holatlar bo'yicha default xabar shablonlari</strong>
                    <button type="button" class="btn btn-sm" onclick="closeTemplatesModal()">Yopish</button>
                </div>
                <div class="modal-body modal-body-left">
                    <p style="font-size:0.84rem;color:var(--ink-2);margin-bottom:12px;">
                        Admin holatni o'zgartirib, izoh maydoniga yangi matn yozmasdan saqlaganda foydalanuvchiga uning tiliga mos quyidagi xabar yuboriladi.
                    </p>
                    <div class="segmented" role="tablist" aria-label="Shablon tili">
                        <button type="button" class="seg-btn active" data-tpl-lang="uz" onclick="switchTemplateLang('uz', this)">O'zbekcha</button>
                        <button type="button" class="seg-btn" data-tpl-lang="ru" onclick="switchTemplateLang('ru', this)">Русский</button>
                        <button type="button" class="seg-btn" data-tpl-lang="en" onclick="switchTemplateLang('en', this)">English</button>
                    </div>
                    <div id="tplLoading" style="padding:20px 0;color:var(--ink-3);font-size:0.86rem;">Yuklanmoqda...</div>
                    <div id="tplFields" class="tpl-group" style="display:none;">
                        <div class="tpl-field">
                            <label for="tpl-new">Yangi holatiga o'tganda</label>
                            <textarea id="tpl-new" class="dispatch-textarea" rows="3" oninput="syncCurrentTemplateField('new', this.value)"></textarea>
                        </div>
                        <div class="tpl-field">
                            <label for="tpl-in_progress">Ko'rib chiqilmoqda holatiga o'tganda</label>
                            <textarea id="tpl-in_progress" class="dispatch-textarea" rows="3" oninput="syncCurrentTemplateField('in_progress', this.value)"></textarea>
                        </div>
                        <div class="tpl-field">
                            <label for="tpl-resolved">Hal qilindi holatiga o'tganda</label>
                            <textarea id="tpl-resolved" class="dispatch-textarea" rows="3" oninput="syncCurrentTemplateField('resolved', this.value)"></textarea>
                        </div>
                    </div>
                    <div class="modal-foot">
                        <div id="tplSaveMsg" class="save-msg"></div>
                        <div class="dispatch-actions">
                            <button type="button" class="btn btn-sm" onclick="closeTemplatesModal()">Bekor qilish</button>
                            <button type="button" id="tplSaveBtn" class="btn btn-primary btn-sm" onclick="saveTemplates()">Shablonlarni saqlash</button>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    """

    extra_script = """<script>
        var cmpStatusFilter = 'all';
        var activeTplLang = 'uz';
        var tplCache = {
            uz: { new: '', in_progress: '', resolved: '' },
            ru: { new: '', in_progress: '', resolved: '' },
            en: { new: '', in_progress: '', resolved: '' }
        };

        function setCmpStatus(val, btn) {
            cmpStatusFilter = val;
            btn.parentElement.querySelectorAll('.seg-btn').forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            filterComplaints();
        }
        function filterComplaints() {
            var q = (document.getElementById('cmpSearch').value || '').toLowerCase().trim();
            var cat = document.getElementById('cmpCategory').value;
            var rows = document.querySelectorAll('#complaintsBody tr[data-search]');
            var visible = 0;
            rows.forEach(function (row) {
                var okQ = !q || (row.getAttribute('data-search') || '').indexOf(q) !== -1;
                var okS = cmpStatusFilter === 'all' || row.getAttribute('data-status') === cmpStatusFilter;
                var okC = cat === 'all' || row.getAttribute('data-category') === cat;
                var show = okQ && okS && okC;
                row.style.display = show ? '' : 'none';
                if (show) visible++;
            });
            document.getElementById('cmpVisible').textContent = visible;
        }
        function refreshComplaintMetrics() {
            var rows = document.querySelectorAll('#complaintsBody tr[data-status]');
            var cnt = { new: 0, in_progress: 0, resolved: 0 };
            rows.forEach(function (row) {
                var st = row.getAttribute('data-status');
                if (cnt.hasOwnProperty(st)) cnt[st]++;
            });
            var mNew = document.getElementById('metricNew');
            var mProg = document.getElementById('metricProg');
            var mRes = document.getElementById('metricRes');
            if (mNew) mNew.textContent = cnt.new;
            if (mProg) mProg.textContent = cnt.in_progress;
            if (mRes) mRes.textContent = cnt.resolved;
        }
        function markUserBlockedUI(id) {
            var box = document.getElementById('cmp-user-' + id);
            if (!box || box.getAttribute('data-blocked') === '1') return;
            box.setAttribute('data-blocked', '1');
            var head = box.querySelector('.user-head-line');
            if (head && !head.querySelector('.blocked-dot')) {
                var dot = document.createElement('span');
                dot.className = 'blocked-dot';
                dot.title = 'Foydalanuvchi botni bloklagan';
                dot.setAttribute('aria-hidden', 'true');
                head.insertBefore(dot, head.firstChild);
            }
            var meta = box.querySelector('.cell-meta');
            if (meta && !meta.querySelector('.blocked-lbl')) {
                var sep = document.createElement('span');
                sep.setAttribute('aria-hidden', 'true');
                sep.textContent = '·';
                var lbl = document.createElement('span');
                lbl.className = 'state-danger blocked-lbl';
                lbl.style.fontWeight = '600';
                lbl.textContent = 'Bloklagan';
                meta.appendChild(sep);
                meta.appendChild(lbl);
            }
        }
        function openPhotoModal(url, id) {
            var img = document.getElementById('photoModalImg');
            var fb = document.getElementById('photoFallback');
            fb.style.display = 'none';
            img.style.display = 'inline-block';
            img.src = url;
            document.getElementById('photoModalTitle').textContent = 'Murojaat #' + id + ' rasmi';
            document.getElementById('photoModal').classList.add('open');
        }
        function onPhotoLoaded() {
            document.getElementById('photoFallback').style.display = 'none';
            document.getElementById('photoModalImg').style.display = 'inline-block';
        }
        function onPhotoError() {
            document.getElementById('photoModalImg').style.display = 'none';
            document.getElementById('photoFallback').style.display = 'block';
        }
        function closePhotoModal() {
            document.getElementById('photoModal').classList.remove('open');
            document.getElementById('photoModalImg').src = '';
        }
        function closeHistoryModal() {
            document.getElementById('historyModal').classList.remove('open');
        }
        async function openHistoryModal(id) {
            var modal = document.getElementById('historyModal');
            var body = document.getElementById('historyModalBody');
            document.getElementById('historyModalTitle').textContent = 'Murojaat #' + id + ' — yuborilgan xabarlar tarixi';
            body.innerHTML = '<div class="state-muted">Yuklanmoqda...</div>';
            modal.classList.add('open');
            try {
                var res = await fetch('/admin/api/complaints/' + id + '/messages');
                var data = await res.json();
                if (!res.ok) {
                    body.innerHTML = '';
                    var errDiv = document.createElement('div');
                    errDiv.className = 'state-danger';
                    errDiv.textContent = data.detail || 'Tarixni yuklab bo\\'lmadi';
                    body.appendChild(errDiv);
                    return;
                }
                var items = data.messages || [];
                if (!items.length) {
                    body.innerHTML = '';
                    var empty = document.createElement('div');
                    empty.className = 'empty-box';
                    empty.style.padding = '28px 12px';
                    var h3 = document.createElement('h3');
                    h3.textContent = 'Xabarlar tarixi bo\\'sh';
                    var p = document.createElement('p');
                    p.textContent = 'Bu murojaat bo\\'yicha hali foydalanuvchiga xabar yuborilmagan.';
                    empty.appendChild(h3);
                    empty.appendChild(p);
                    body.appendChild(empty);
                    return;
                }
                var list = document.createElement('div');
                list.className = 'history-list';
                items.forEach(function (item) {
                    var card = document.createElement('div');
                    card.className = 'history-item';

                    var meta = document.createElement('div');
                    meta.className = 'history-meta';

                    var left = document.createElement('div');
                    left.className = 'history-meta-left';

                    var stSpan = document.createElement('strong');
                    stSpan.className = 'state-' + (item.status_tone || 'muted');
                    stSpan.textContent = item.status_label || item.status;

                    var sep1 = document.createElement('span');
                    sep1.setAttribute('aria-hidden', 'true');
                    sep1.textContent = '·';

                    var kindSpan = document.createElement('span');
                    kindSpan.textContent = item.is_default_template ? 'Default shablon' : 'Maxsus izoh';

                    var sep2 = document.createElement('span');
                    sep2.setAttribute('aria-hidden', 'true');
                    sep2.textContent = '·';

                    var langSpan = document.createElement('span');
                    langSpan.textContent = item.language_label || item.language;

                    var sep3 = document.createElement('span');
                    sep3.setAttribute('aria-hidden', 'true');
                    sep3.textContent = '·';

                    var delivSpan = document.createElement('span');
                    if (item.delivery_status === 'sent') {
                        delivSpan.className = 'state-ok';
                        delivSpan.textContent = 'Yuborildi';
                    } else if (item.delivery_status === 'blocked') {
                        delivSpan.className = 'state-danger';
                        delivSpan.textContent = 'Bloklagan';
                    } else {
                        delivSpan.className = 'state-warn';
                        delivSpan.textContent = 'Yuborilmadi';
                    }

                    left.appendChild(stSpan);
                    left.appendChild(sep1);
                    left.appendChild(kindSpan);
                    left.appendChild(sep2);
                    left.appendChild(langSpan);
                    left.appendChild(sep3);
                    left.appendChild(delivSpan);

                    var timeSpan = document.createElement('span');
                    timeSpan.className = 'tabular';
                    timeSpan.textContent = item.created_at || '—';

                    meta.appendChild(left);
                    meta.appendChild(timeSpan);

                    var textDiv = document.createElement('div');
                    textDiv.className = 'history-text';
                    textDiv.textContent = item.message_text || '';

                    card.appendChild(meta);
                    card.appendChild(textDiv);
                    list.appendChild(card);
                });
                body.innerHTML = '';
                body.appendChild(list);
            } catch (e) {
                body.innerHTML = '<div class="state-danger">Tarmoq xatoligi</div>';
            }
        }
        function closeTemplatesModal() {
            document.getElementById('templatesModal').classList.remove('open');
        }
        function renderTemplateFields() {
            var map = tplCache[activeTplLang] || {};
            document.getElementById('tpl-new').value = map.new || '';
            document.getElementById('tpl-in_progress').value = map.in_progress || '';
            document.getElementById('tpl-resolved').value = map.resolved || '';
        }
        function switchTemplateLang(lang, btn) {
            activeTplLang = lang;
            btn.parentElement.querySelectorAll('.seg-btn').forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            renderTemplateFields();
        }
        function syncCurrentTemplateField(cmpStatus, val) {
            if (!tplCache[activeTplLang]) tplCache[activeTplLang] = {};
            tplCache[activeTplLang][cmpStatus] = val;
        }
        async function openTemplatesModal() {
            var modal = document.getElementById('templatesModal');
            var loadingEl = document.getElementById('tplLoading');
            var fieldsEl = document.getElementById('tplFields');
            var msgEl = document.getElementById('tplSaveMsg');
            msgEl.textContent = '';
            loadingEl.style.display = 'block';
            fieldsEl.style.display = 'none';
            modal.classList.add('open');
            try {
                var res = await fetch('/admin/api/complaint-templates');
                var data = await res.json();
                if (!res.ok) {
                    loadingEl.textContent = data.detail || 'Shablonlarni yuklab bo\\'lmadi';
                    return;
                }
                (data.templates || []).forEach(function (item) {
                    if (!tplCache[item.language]) tplCache[item.language] = {};
                    tplCache[item.language][item.status] = item.body || '';
                });
                loadingEl.style.display = 'none';
                fieldsEl.style.display = 'flex';
                renderTemplateFields();
            } catch (e) {
                loadingEl.textContent = 'Tarmoq xatoligi';
            }
        }
        async function saveTemplates() {
            var btn = document.getElementById('tplSaveBtn');
            var msgEl = document.getElementById('tplSaveMsg');
            btn.disabled = true;
            msgEl.style.color = 'var(--ink-3)';
            msgEl.textContent = 'Saqlanmoqda...';
            var items = [];
            ['uz', 'ru', 'en'].forEach(function (lang) {
                ['new', 'in_progress', 'resolved'].forEach(function (st) {
                    items.push({
                        language: lang,
                        status: st,
                        body: (tplCache[lang] && tplCache[lang][st]) || ''
                    });
                });
            });
            try {
                var res = await fetch('/admin/api/complaint-templates', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ items: items })
                });
                var data = await res.json();
                if (res.ok && data.ok) {
                    (data.templates || []).forEach(function (item) {
                        if (!tplCache[item.language]) tplCache[item.language] = {};
                        tplCache[item.language][item.status] = item.body || '';
                    });
                    renderTemplateFields();
                    msgEl.style.color = 'var(--ok)';
                    msgEl.textContent = 'Barcha shablonlar saqlandi';
                } else {
                    msgEl.style.color = 'var(--danger)';
                    msgEl.textContent = data.detail || 'Saqlashda xatolik';
                }
            } catch (e) {
                msgEl.style.color = 'var(--danger)';
                msgEl.textContent = 'Tarmoq xatoligi';
            } finally {
                btn.disabled = false;
            }
        }
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                closePhotoModal();
                closeHistoryModal();
                closeTemplatesModal();
            }
        });
        async function saveComplaint(id, btn) {
            var status = document.getElementById('status-' + id).value;
            var adminNote = document.getElementById('note-' + id).value;
            var notifyUser = document.getElementById('notify-' + id).checked;
            var msgEl = document.getElementById('msg-' + id);
            var histBtn = document.getElementById('history-btn-' + id);
            btn.disabled = true;
            msgEl.style.color = 'var(--ink-3)';
            msgEl.textContent = 'Saqlanmoqda...';
            try {
                var res = await fetch('/admin/api/complaints/' + id, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ status: status, admin_note: adminNote, notify_user: notifyUser })
                });
                var data = await res.json();
                if (res.ok && data.ok) {
                    if (typeof data.history_count === 'number' && histBtn) {
                        histBtn.textContent = 'Tarix (' + data.history_count + ')';
                    }
                    btn.closest('tr').setAttribute('data-status', status);
                    refreshComplaintMetrics();
                    if (data.user_blocked) {
                        markUserBlockedUI(id);
                    }
                    if (data.skipped_duplicate) {
                        msgEl.style.color = 'var(--ink-2)';
                        msgEl.textContent = 'O\\'zgarish yo\\'q — xabar qayta yuborilmadi';
                    } else if (data.user_blocked) {
                        msgEl.style.color = 'var(--danger)';
                        msgEl.textContent = 'Saqlandi · Foydalanuvchi botni bloklagan (xabar bormadi)';
                    } else if (data.send_failed) {
                        msgEl.style.color = 'var(--danger)';
                        msgEl.textContent = 'Saqlandi, lekin xabar yuborishda xatolik';
                    } else if (data.notified) {
                        msgEl.style.color = 'var(--ok)';
                        msgEl.textContent = data.used_default_template
                            ? 'Saqlandi va default xabar yuborildi'
                            : 'Saqlandi va xabar yuborildi';
                    } else {
                        msgEl.style.color = 'var(--ok)';
                        msgEl.textContent = 'Saqlandi';
                    }
                } else {
                    msgEl.style.color = 'var(--danger)';
                    msgEl.textContent = data.detail || 'Xatolik yuz berdi';
                }
            } catch (e) {
                msgEl.style.color = 'var(--danger)';
                msgEl.textContent = 'Tarmoq xatoligi';
            } finally {
                btn.disabled = false;
            }
        }
    </script>"""

    primary_action = (
        '<button type="button" class="btn btn-primary" onclick="location.reload()">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>'
        '<span>Yangilash</span>'
        '</button>'
    )

    return _render_shell(
        title="Murojaatlar",
        breadcrumb="Murojaatlar",
        active_nav="complaints",
        users_count=users_count,
        pending_complaints=pending_count,
        districts_count=districts_count,
        json_href="/admin/api/complaints",
        primary_action_html=primary_action,
        body_html=body_html,
        extra_script=extra_script,
    )


def _render_air_html(
    rows: list[dict],
    tz: ZoneInfo,
    *,
    users_count: int,
    pending_complaints: int,
    total_logs: int,
) -> str:
    total = len(rows)
    active_alerts = sum(1 for r in rows if r["alert_active"])
    aqi_values = [r["aqi"] for r in rows if r["aqi"] is not None]
    avg_aqi = round(sum(aqi_values) / len(aqi_values)) if aqi_values else 0
    avg_label, avg_tone, _ = _aqi_meta(avg_aqi if aqi_values else None)
    global_count = sum(1 for r in rows if r["group"] == "global")

    table_rows: list[str] = []
    for r in rows:
        lvl_label, tone, pct = _aqi_meta(r["aqi"])
        aqi_str = str(r["aqi"]) if r["aqi"] is not None else "—"
        pm25_str = f"{r['pm2_5']:.1f}" if r["pm2_5"] is not None else "—"
        pm10_str = f"{r['pm10']:.1f}" if r["pm10"] is not None else "—"

        kind_label = {
            "city": "Toshkent tumani",
            "region": "Viloyat markazi",
            "global": r["country"] or "Global shahar",
        }[r["group"]]

        alert_badge = (
            '<span class="state-text state-danger">Ogohlantirish faol</span>'
            if r["alert_active"]
            else '<span class="state-text state-ok">Me\'yorda</span>'
        )
        poll_text = "Avto (30 daq)" if r["poll_enabled"] else ("Obunali" if r["subscribers"] > 0 else "Talab bo'yicha")

        search_blob = f"{r['name_uz'].lower()} {r['slug'].lower()} {(r['country'] or '').lower()} {kind_label.lower()}"

        table_rows.append(f"""
        <tr data-group="{r['group']}"
            data-alert="{'yes' if r['alert_active'] else 'no'}"
            data-search="{html.escape(search_blob)}">
            <td data-label="Hudud">
                <div class="cell-primary">{html.escape(r['name_uz'])}</div>
                <div class="cell-meta">
                    <span>{html.escape(kind_label)}</span>
                    <span aria-hidden="true">·</span>
                    <span class="mono">{r['lat']:.2f}, {r['lon']:.2f}</span>
                </div>
            </td>
            <td data-label="AQI">
                <div class="aqi-meter">
                    <strong class="tabular state-{tone}" style="min-width:30px;">{aqi_str}</strong>
                    <div class="aqi-track" aria-hidden="true"><div class="aqi-fill {tone}" style="width:{pct}%;"></div></div>
                    <span class="state-{tone}" style="font-size:0.78rem;font-weight:600;white-space:nowrap;">{lvl_label}</span>
                </div>
            </td>
            <td data-label="PM2.5 / PM10">
                <span class="tabular">{pm25_str} / {pm10_str}</span>
                <div class="cell-meta">µg/m³</div>
            </td>
            <td data-label="Obunachilar">
                <span class="tabular">{r['subscribers']}</span>
                <div class="cell-meta">{poll_text}</div>
            </td>
            <td data-label="Holat">{alert_badge}</td>
            <td data-label="Oxirgi o'lchov">
                <span class="tabular" style="color:var(--ink-2);font-size:0.8rem;white-space:nowrap;">{html.escape(r['recorded_at'])}</span>
            </td>
        </tr>
        """)

    tbody_html = "".join(table_rows) if table_rows else """
        <tr>
            <td colspan="6" class="cell-block">
                <div class="empty-box">
                    <h3>Hududlar topilmadi</h3>
                    <p>Baza to'ldirilgandan so'ng tumanlar va havo sifati o'lchovlari shu yerda ko'rinadi.</p>
                </div>
            </td>
        </tr>
    """

    body_html = f"""
        <div class="page-head">
            <div>
                <h1>Hududlar va havo sifati</h1>
                <p>Kuzatuvdagi tumanlar, viloyatlar va foydalanuvchilar qo'shgan global shaharlar bo'yicha oxirgi AQI holati.</p>
            </div>
            <div class="page-stamp tabular">Yangilangan: {datetime.now(tz).strftime("%Y-%m-%d %H:%M")}</div>
        </div>

        <section class="metric-strip" aria-label="Havo monitoringi ko'rsatkichlari">
            <div class="metric-cell">
                <span class="metric-label">Jami hududlar</span>
                <span class="metric-val">{total}</span>
                <span class="metric-sub tabular">Global shaharlar: {global_count}</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">O'rtacha AQI</span>
                <span class="metric-val state-{avg_tone}">{avg_aqi if aqi_values else '—'}</span>
                <span class="metric-sub">{avg_label}</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Faol ogohlantirishlar</span>
                <span class="metric-val" style="color:{'var(--danger)' if active_alerts else 'var(--ok)'};">{active_alerts}</span>
                <span class="metric-sub">Xavfli AQI chegarasida</span>
            </div>
            <div class="metric-cell">
                <span class="metric-label">Bazadagi o'lchovlar</span>
                <span class="metric-val">{total_logs}</span>
                <span class="metric-sub">Jami saqlangan yozuvlar</span>
            </div>
        </section>

        <section class="panel" aria-label="Hududlar jadvali">
            <div class="toolbar">
                <div class="search-wrap">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
                    <input id="airSearch" class="search-input" type="search" placeholder="Hudud, shahar yoki davlat bo'yicha qidirish..." oninput="filterAir()">
                </div>
                <div class="toolbar-filters">
                    <div class="segmented" role="group" aria-label="Hudud turi">
                        <button type="button" class="seg-btn active" onclick="setAirGroup('all', this)">Barchasi</button>
                        <button type="button" class="seg-btn" onclick="setAirGroup('city', this)">Toshkent</button>
                        <button type="button" class="seg-btn" onclick="setAirGroup('region', this)">Viloyatlar</button>
                        <button type="button" class="seg-btn" onclick="setAirGroup('global', this)">Global</button>
                        <button type="button" class="seg-btn" onclick="setAirGroup('alert', this)">Xavf faol</button>
                    </div>
                </div>
            </div>

            <div class="table-scroll">
                <table class="responsive-table">
                    <thead>
                        <tr>
                            <th>Hudud</th>
                            <th>Oxirgi AQI</th>
                            <th>PM2.5 / PM10</th>
                            <th>Obunachilar</th>
                            <th>Holat</th>
                            <th>Oxirgi o'lchov</th>
                        </tr>
                    </thead>
                    <tbody id="airBody">
                        {tbody_html}
                    </tbody>
                </table>
            </div>

            <div class="panel-foot">
                <span>Ko'rsatilmoqda: <strong id="airVisible" class="tabular">{total}</strong> / <span class="tabular">{total}</span></span>
                <span class="tabular">Oxirgi yuklash: {datetime.now(tz).strftime("%H:%M:%S")}</span>
            </div>
        </section>
    """

    extra_script = """<script>
        var airFilter = 'all';
        function setAirGroup(val, btn) {
            airFilter = val;
            btn.parentElement.querySelectorAll('.seg-btn').forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            filterAir();
        }
        function filterAir() {
            var q = (document.getElementById('airSearch').value || '').toLowerCase().trim();
            var rows = document.querySelectorAll('#airBody tr[data-search]');
            var visible = 0;
            rows.forEach(function (row) {
                var okQ = !q || (row.getAttribute('data-search') || '').indexOf(q) !== -1;
                var okG = true;
                if (airFilter === 'alert') {
                    okG = row.getAttribute('data-alert') === 'yes';
                } else if (airFilter !== 'all') {
                    okG = row.getAttribute('data-group') === airFilter;
                }
                var show = okQ && okG;
                row.style.display = show ? '' : 'none';
                if (show) visible++;
            });
            document.getElementById('airVisible').textContent = visible;
        }
    </script>"""

    primary_action = (
        '<button type="button" class="btn btn-primary" onclick="location.reload()">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>'
        '<span>Yangilash</span>'
        '</button>'
    )

    return _render_shell(
        title="Hududlar va AQI",
        breadcrumb="Hududlar va AQI",
        active_nav="air",
        users_count=users_count,
        pending_complaints=pending_complaints,
        districts_count=total,
        json_href="/admin/api/air",
        primary_action_html=primary_action,
        body_html=body_html,
        extra_script=extra_script,
    )


async def _load_nav_counts(session) -> tuple[int, int, int]:
    users_count = int(await session.scalar(select(func.count()).select_from(User)) or 0)
    pending_complaints = int(
        await session.scalar(
            select(func.count())
            .select_from(Complaint)
            .where(Complaint.status.in_([ComplaintStatus.NEW, ComplaintStatus.IN_PROGRESS]))
        )
        or 0
    )
    districts_count = int(
        await session.scalar(
            select(func.count()).select_from(District).where(District.is_active.is_(True))
        )
        or 0
    )
    return users_count, pending_complaints, districts_count


async def _collect_air_rows(session, tz: ZoneInfo) -> tuple[list[dict], int]:
    districts = (
        await session.scalars(
            select(District)
            .where(District.is_active.is_(True))
            .order_by(District.poll_enabled.desc(), District.id.asc())
        )
    ).all()

    # Har bir hududning oxirgi o'lchovi (bitta so'rov bilan)
    latest_subq = (
        select(
            AirQualityLog.district_id,
            func.max(AirQualityLog.recorded_at).label("max_rec"),
        )
        .group_by(AirQualityLog.district_id)
        .subquery()
    )
    latest_logs = (
        await session.scalars(
            select(AirQualityLog).join(
                latest_subq,
                (AirQualityLog.district_id == latest_subq.c.district_id)
                & (AirQualityLog.recorded_at == latest_subq.c.max_rec),
            )
        )
    ).all()
    log_by_dist = {item.district_id: item for item in latest_logs}

    sub_rows = (
        await session.execute(
            select(
                func.coalesce(User.home_district_id, User.district_id).label("did"),
                func.count(User.id).label("cnt"),
            )
            .where(User.is_active.is_(True))
            .group_by("did")
        )
    ).all()
    subs_by_dist = {did: int(cnt) for did, cnt in sub_rows if did is not None}

    total_logs = int(await session.scalar(select(func.count()).select_from(AirQualityLog)) or 0)

    items: list[dict] = []
    for d in districts:
        latest = log_by_dist.get(d.id)
        if (d.slug or "").startswith("loc-"):
            group = "global"
        elif d.kind == DistrictKind.CITY_DISTRICT:
            group = "city"
        else:
            group = "region"
        items.append(
            {
                "id": d.id,
                "slug": d.slug,
                "name_uz": d.name_uz,
                "country": d.country,
                "group": group,
                "lat": d.lat,
                "lon": d.lon,
                "poll_enabled": d.poll_enabled,
                "alert_active": d.alert_active,
                "subscribers": subs_by_dist.get(d.id, 0),
                "aqi": latest.aqi if latest else None,
                "pm2_5": latest.pm2_5 if latest else None,
                "pm10": latest.pm10 if latest else None,
                "recorded_at": _format_dt(latest.recorded_at, tz) if latest else "—",
            }
        )
    return items, total_logs


@admin_router.get("", response_class=HTMLResponse)
@admin_router.get("/", response_class=HTMLResponse)
@admin_router.get("/users", response_class=HTMLResponse)
async def admin_users_page(request: Request) -> HTMLResponse:
    """Admin panel: Foydalanuvchilar ro'yxati va statistikasi HTML sahifasi."""
    settings = get_settings()
    async with get_session_factory()() as session:
        users = (
            await session.scalars(
                select(User)
                .options(selectinload(User.saved_locations))
                .order_by(User.id.desc())
            )
        ).all()
        _, pending_complaints, districts_count = await _load_nav_counts(session)

    content = _render_admin_html(
        list(users),
        settings.tz,
        pending_complaints=pending_complaints,
        districts_count=districts_count,
    )
    return HTMLResponse(content=content)


@admin_router.get("/complaints", response_class=HTMLResponse)
async def admin_complaints_page(request: Request) -> HTMLResponse:
    """Admin panel: Murojaatlar ro'yxati HTML sahifasi."""
    settings = get_settings()
    async with get_session_factory()() as session:
        complaints = (
            await session.scalars(select(Complaint).order_by(Complaint.id.desc()))
        ).all()
        users_count, _, districts_count = await _load_nav_counts(session)
    return HTMLResponse(
        content=_render_complaints_html(
            list(complaints),
            settings.tz,
            users_count=users_count,
            districts_count=districts_count,
        )
    )


@admin_router.get("/air", response_class=HTMLResponse)
async def admin_air_page(request: Request) -> HTMLResponse:
    """Admin panel: Hududlar va AQI monitoringi HTML sahifasi."""
    settings = get_settings()
    async with get_session_factory()() as session:
        rows, total_logs = await _collect_air_rows(session, settings.tz)
        users_count, pending_complaints, _ = await _load_nav_counts(session)
    return HTMLResponse(
        content=_render_air_html(
            rows,
            settings.tz,
            users_count=users_count,
            pending_complaints=pending_complaints,
            total_logs=total_logs,
        )
    )


@admin_router.get("/api/air")
async def admin_air_json(request: Request) -> JSONResponse:
    """Hududlar va oxirgi AQI holatini JSON formatida olish."""
    settings = get_settings()
    async with get_session_factory()() as session:
        rows, total_logs = await _collect_air_rows(session, settings.tz)
    return JSONResponse(
        {
            "total_districts": len(rows),
            "total_logs": total_logs,
            "active_alerts": sum(1 for r in rows if r["alert_active"]),
            "districts": rows,
        }
    )


@admin_router.get("/api/complaints")
async def admin_complaints_json(request: Request) -> JSONResponse:
    """Murojaatlar ro'yxatini JSON formatida olish."""
    settings = get_settings()
    async with get_session_factory()() as session:
        complaints = (
            await session.scalars(select(Complaint).order_by(Complaint.id.desc()))
        ).all()

    items = [
        {
            "id": c.id,
            "status": c.status.value,
            "category": c.category.value,
            "text": c.text,
            "admin_note": c.admin_note,
            "lat": c.lat,
            "lon": c.lon,
            "location_is_approx": c.location_is_approx,
            "has_photo": bool(c.photo_path or c.photo_file_id),
            "photo_url": f"/admin/complaints/{c.id}/photo" if (c.photo_path or c.photo_file_id) else None,
            "district": c.district.name_uz if c.district else None,
            "user_telegram_id": c.user.telegram_id if c.user else None,
            "user_username": c.user.username if c.user else None,
            "user_full_name": c.user.full_name if c.user else None,
            "user_language": c.user.language if c.user else None,
            "user_is_active": c.user.is_active if c.user else None,
            "history_count": len(getattr(c, "messages", []) or []),
            "created_at": _format_dt(c.created_at, settings.tz),
            "updated_at": _format_dt(c.updated_at, settings.tz),
        }
        for c in complaints
    ]
    pending = sum(
        1 for c in complaints if c.status in (ComplaintStatus.NEW, ComplaintStatus.IN_PROGRESS)
    )
    return JSONResponse({"total": len(items), "pending": pending, "complaints": items})


class ComplaintUpdateRequest(BaseModel):
    status: ComplaintStatus
    admin_note: str | None = None
    notify_user: bool = False


class ComplaintTemplateItemRequest(BaseModel):
    status: ComplaintStatus
    language: Literal["uz", "ru", "en"]
    body: str


class ComplaintTemplatesUpdateRequest(BaseModel):
    items: list[ComplaintTemplateItemRequest]


@admin_router.post("/api/complaints/{complaint_id}")
async def admin_update_complaint(
    complaint_id: int,
    body: ComplaintUpdateRequest,
    request: Request,
) -> JSONResponse:
    """Murojaat holati va izohini yangilash hamda kerak bo'lgandagina Telegram xabar yuborish."""
    settings = get_settings()
    clean_note = normalize_multiline_text(body.admin_note)

    notified = False
    skipped_duplicate = False
    used_default_template = False
    user_blocked = False
    send_failed = False
    history_count = 0

    async with get_session_factory()() as session:
        complaint = await session.get(Complaint, complaint_id)
        if complaint is None:
            raise HTTPException(status_code=404, detail="Murojaat topilmadi")

        old_status = complaint.status
        old_note = normalize_multiline_text(complaint.admin_note)
        status_changed = body.status != old_status
        note_changed = clean_note != old_note
        history_count = len(getattr(complaint, "messages", []) or [])

        if status_changed or note_changed:
            complaint.status = body.status
            complaint.admin_note = clean_note
            await session.commit()
            await session.refresh(complaint)

        target_user = complaint.user

        # Holat ham, izoh ham o'zgarmagan bo'lsa qayta-qayta xabar yubormaymiz
        if body.notify_user and not status_changed and not note_changed:
            skipped_duplicate = True
        elif body.notify_user and ((note_changed and clean_note is not None) or status_changed):
            if target_user is None or not settings.bot_token:
                pass
            elif not target_user.is_active:
                user_blocked = True
            else:
                lang = normalize_lang(target_user.language)
                if note_changed and clean_note is not None:
                    used_default_template = False
                    sent_body = clean_note
                else:
                    used_default_template = True
                    sent_body = await get_template_body(session, body.status, lang)

                msg_text = build_complaint_telegram_message(
                    complaint_id=complaint_id,
                    cmp_status=body.status,
                    lang=lang,
                    body_text=sent_body,
                    is_default_template=used_default_template,
                )

                app_bot = getattr(request.app.state, "bot", None)
                bot = app_bot or create_bot(settings)
                owns_bot = app_bot is None
                delivery_status = ComplaintDeliveryStatus.FAILED
                try:
                    await bot.send_message(target_user.telegram_id, msg_text)
                    notified = True
                    delivery_status = ComplaintDeliveryStatus.SENT
                except TelegramForbiddenError:
                    target_user.is_active = False
                    user_blocked = True
                    delivery_status = ComplaintDeliveryStatus.BLOCKED
                    log.info(
                        "Foydalanuvchi %s botni bloklagan (murojaat #%d)",
                        target_user.telegram_id,
                        complaint_id,
                    )
                except Exception as exc:
                    send_failed = True
                    delivery_status = ComplaintDeliveryStatus.FAILED
                    log.warning("Murojaat #%d xabarnomasi yuborilmadi: %r", complaint_id, exc)
                finally:
                    if owns_bot:
                        await bot.session.close()

                await record_complaint_message(
                    session,
                    complaint_id=complaint_id,
                    cmp_status=body.status,
                    lang=lang,
                    message_text=sent_body,
                    is_default_template=used_default_template,
                    delivery_status=delivery_status,
                )
                await session.commit()
                history_count += 1

    return JSONResponse({
        "ok": True,
        "id": complaint_id,
        "status": body.status.value,
        "admin_note": clean_note,
        "notified": notified,
        "skipped_duplicate": skipped_duplicate,
        "used_default_template": used_default_template,
        "user_blocked": user_blocked,
        "send_failed": send_failed,
        "history_count": history_count,
    })


@admin_router.get("/api/complaints/{complaint_id}/messages")
async def admin_complaint_messages(complaint_id: int, request: Request) -> JSONResponse:
    """Murojaat bo'yicha yuborilgan xabarlar tarixini JSON formatida olish."""
    settings = get_settings()
    async with get_session_factory()() as session:
        complaint = await session.get(Complaint, complaint_id)
        if complaint is None:
            raise HTTPException(status_code=404, detail="Murojaat topilmadi")
        rows = (
            await session.scalars(
                select(ComplaintMessage)
                .where(ComplaintMessage.complaint_id == complaint_id)
                .order_by(ComplaintMessage.id.asc())
            )
        ).all()

    return JSONResponse({
        "complaint_id": complaint_id,
        "messages": [
            {
                "id": item.id,
                "status": item.status.value,
                "status_label": _complaint_status_label(item.status),
                "status_tone": _complaint_status_tone(item.status),
                "language": item.language,
                "language_label": _lang_name(item.language),
                "message_text": item.message_text,
                "is_default_template": item.is_default_template,
                "delivery_status": item.delivery_status.value,
                "created_at": _format_dt(item.created_at, settings.tz),
            }
            for item in rows
        ],
    })


@admin_router.get("/api/complaint-templates")
async def admin_get_complaint_templates(request: Request) -> JSONResponse:
    """Holat va tillar bo'yicha default murojaat shablonlarini olish."""
    settings = get_settings()
    async with get_session_factory()() as session:
        rows = await get_complaint_templates(session)

    return JSONResponse({
        "templates": [
            {
                "status": item.status.value,
                "language": item.language,
                "body": item.body,
                "updated_at": _format_dt(item.updated_at, settings.tz),
            }
            for item in rows
        ]
    })


@admin_router.post("/api/complaint-templates")
async def admin_update_complaint_templates(
    body: ComplaintTemplatesUpdateRequest,
    request: Request,
) -> JSONResponse:
    """Holat va tillar bo'yicha default murojaat shablonlarini yangilash."""
    settings = get_settings()
    updates = [(item.status, item.language, item.body) for item in body.items]
    async with get_session_factory()() as session:
        rows = await update_complaint_templates(session, updates)

    return JSONResponse({
        "ok": True,
        "templates": [
            {
                "status": item.status.value,
                "language": item.language,
                "body": item.body,
                "updated_at": _format_dt(item.updated_at, settings.tz),
            }
            for item in rows
        ],
    })


@admin_router.get("/complaints/{complaint_id}/photo")
async def admin_complaint_photo(complaint_id: int, request: Request) -> Response:
    """Murojaat rasmini diskdan yoki Telegram file_id orqali proksi qilib qaytaradi."""
    settings = get_settings()
    async with get_session_factory()() as session:
        complaint = await session.get(Complaint, complaint_id)
        if complaint is None or (not complaint.photo_path and not complaint.photo_file_id):
            raise HTTPException(status_code=404, detail="Rasm topilmadi")
        photo_path = complaint.photo_path
        photo_file_id = complaint.photo_file_id

    if photo_path:
        media_root = Path(settings.media_dir).resolve()
        candidate = (media_root / photo_path).resolve()
        if candidate.is_relative_to(media_root) and candidate.is_file():
            mime, _ = mimetypes.guess_type(candidate.name)
            return Response(
                content=candidate.read_bytes(),
                media_type=mime or "image/jpeg",
                headers={"Cache-Control": "private, max-age=3600"},
            )

    if photo_file_id and settings.bot_token:
        app_bot = getattr(request.app.state, "bot", None)
        bot = app_bot or create_bot(settings)
        owns_bot = app_bot is None
        try:
            tg_file = await bot.get_file(photo_file_id)
            if tg_file.file_path:
                buf = io.BytesIO()
                await bot.download_file(tg_file.file_path, destination=buf)
                mime, _ = mimetypes.guess_type(tg_file.file_path)
                return Response(
                    content=buf.getvalue(),
                    media_type=mime or "image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"},
                )
        except Exception as exc:
            log.warning("Telegram rasm yuklab olinmadi (#%d): %r", complaint_id, exc)
        finally:
            if owns_bot:
                await bot.session.close()

    raise HTTPException(status_code=404, detail="Rasm mavjud emas")


@admin_router.get("/api/users")
async def admin_users_json(request: Request) -> JSONResponse:
    """Foydalanuvchilar ma'lumotlarini JSON formatida olish."""
    settings = get_settings()
    async with get_session_factory()() as session:
        users = (
            await session.scalars(
                select(User)
                .options(selectinload(User.saved_locations))
                .order_by(User.id.desc())
            )
        ).all()

    data = [
        {
            "id": u.id,
            "telegram_id": u.telegram_id,
            "username": getattr(u, "username", None),
            "full_name": getattr(u, "full_name", None),
            "language": u.language,
            "is_active": u.is_active,
            "alert_enabled": u.alert_enabled,
            "daily_digest": u.daily_digest,
            "digest_time": u.digest_time,
            "timezone": u.timezone,
            "district": u.district.name_uz if u.district else None,
            "district_country": u.district.country if u.district else None,
            "home_district": u.home_district.name_uz if u.home_district else None,
            "home_district_country": u.home_district.country if u.home_district else None,
            "saved_locations": [
                {
                    "district_id": loc.district_id,
                    "name": loc.district.name_uz if loc.district else "",
                    "country": loc.district.country if loc.district else "",
                    "is_home": loc.is_home,
                }
                for loc in (getattr(u, "saved_locations", []) or [])
            ],
            "created_at": _format_dt(u.created_at, settings.tz),
        }
        for u in users
    ]
    return JSONResponse(
        {
            "total": len(data),
            "active": sum(1 for u in users if u.is_active),
            "users": data,
        }
    )
