"""Telegram Mini App API va HTML routeri."""

import hashlib
import hmac
import json
import logging
import urllib.parse
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.config import Settings, get_settings
from app.db.session import get_session_factory
from app.models import District, DistrictKind, User
from app.services.air_quality import build_provider
from app.services.districts import (
    get_district,
    get_or_create_district_by_location,
    list_districts,
    list_user_saved_locations,
    remove_user_location,
    save_user_location,
)
from app.services.geocoding import LocationResult, reverse_geocode, search_locations
from app.services.miniapp import get_miniapp_full_data

log = logging.getLogger(__name__)

miniapp_router = APIRouter(tags=["miniapp"])


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict[str, Any]:
    """Telegram WebApp initData HMAC-SHA256 imzosini tekshiradi."""
    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise ValueError("Missing hash in Telegram initData")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        raise ValueError("Invalid Telegram initData signature")

    result: dict[str, Any] = dict(parsed)
    if "user" in parsed:
        result["user"] = json.loads(parsed["user"])
    return result


def resolve_miniapp_telegram_id(
    request: Request,
    explicit_telegram_id: int | None = None,
    *,
    required: bool = False,
) -> int | None:
    """Mini App so'rovlaridan foydalanuvchi telegram_id sini xavfsiz aniqlaydi.

    BOT_TOKEN sozlangan bo'lsa, X-Telegram-Init-Data imzosi tekshiriladi va query/body
    orqali kelgan tasdiqlanmagan telegram_id e'tiborga olinmaydi.
    """
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    init_data = request.headers.get("X-Telegram-Init-Data", "").strip()

    if init_data:
        if settings.bot_token:
            try:
                verified = verify_telegram_init_data(init_data, settings.bot_token)
                tg_user = verified.get("user") or {}
                uid = tg_user.get("id")
                if uid is None:
                    raise ValueError("Missing user.id")
                return int(uid)
            except Exception as exc:
                raise HTTPException(status_code=401, detail="Invalid Telegram initData") from exc

        # Test/dev muhitida BOT_TOKEN bo'lmasa JSON user.id ni o'qiymiz
        try:
            parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
            if "user" in parsed:
                uid = json.loads(parsed["user"]).get("id")
                if uid is not None:
                    return int(uid)
        except Exception:
            pass
        if explicit_telegram_id is not None:
            return explicit_telegram_id

    if settings.bot_token:
        if required:
            raise HTTPException(status_code=401, detail="Telegram autentifikatsiyasi talab qilinadi")
        return None

    if required and explicit_telegram_id is None:
        raise HTTPException(status_code=401, detail="telegram_id talab qilinadi")
    return explicit_telegram_id


def _normalize_lang(lang: str | None) -> str:
    return lang if lang in ("uz", "ru", "en") else "uz"


@miniapp_router.get("/api/miniapp/districts")
async def get_miniapp_districts(
    request: Request,
    lang: str = "uz",
    telegram_id: int | None = Query(default=None),
) -> JSONResponse:
    """Mini App hudud tanlash modali uchun barcha hududlar ro'yxati."""
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, telegram_id, required=False)

    async with get_session_factory()() as session:
        all_dists = await list_districts(session)

        home_district_info = None
        if tg_id:
            user = await session.scalar(select(User).where(User.telegram_id == tg_id))
            if user and user.home_district:
                home_district_info = {
                    "id": user.home_district.id,
                    "name": user.home_district.name(lang),
                }

    city_dists = []
    region_dists = []
    other_dists = []

    for d in all_dists:
        item = {
            "id": d.id,
            "name": d.name(lang),
            "slug": d.slug,
            "lat": d.lat,
            "lon": d.lon,
        }
        if d.slug.startswith("loc-"):
            other_dists.append(item)
            continue

        if d.kind == DistrictKind.CITY_DISTRICT:
            city_dists.append(item)
        elif d.kind == DistrictKind.REGION:
            region_dists.append(item)
        else:
            other_dists.append(item)

    return JSONResponse({
        "city": sorted(city_dists, key=lambda x: x["name"]),
        "regions": sorted(region_dists, key=lambda x: x["name"]),
        "other": sorted(other_dists, key=lambda x: x["name"]),
        "home": home_district_info,
    })


@miniapp_router.get("/api/miniapp/search")
async def search_districts_global(
    request: Request,
    q: str = Query(..., min_length=1),
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Butun dunyo bo'ylab shaharlar va hududlarni qidirish (Global Geocoding)."""
    lang = _normalize_lang(lang)
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    results = await search_locations(q, owm_api_key=settings.owm_api_key, limit=8)

    formatted = []
    for r in results:
        formatted.append({
            "name": r.display_name(lang),
            "name_uz": r.name_uz,
            "name_ru": r.name_ru,
            "name_en": r.name_en,
            "lat": r.lat,
            "lon": r.lon,
            "country": r.country,
            "admin_area": r.admin_area,
        })
    return JSONResponse(formatted)


class LocationSelectRequest(BaseModel):
    name_uz: str
    name_ru: str
    name_en: str
    lat: float
    lon: float
    country: str = ""
    admin_area: str = ""
    telegram_id: int | None = None
    set_as_home: bool = False


class CoordsSelectRequest(BaseModel):
    lat: float
    lon: float
    telegram_id: int | None = None
    set_as_home: bool = False


@miniapp_router.post("/api/miniapp/select-location")
async def select_location_district(
    request: Request,
    body: LocationSelectRequest,
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Global qidiruvdan tanlangan joylashuvni District qilib olish yoki yaratish."""
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, body.telegram_id, required=False)

    loc = LocationResult(
        name_uz=body.name_uz,
        name_ru=body.name_ru,
        name_en=body.name_en,
        lat=body.lat,
        lon=body.lon,
        country=body.country,
        admin_area=body.admin_area,
    )
    async with get_session_factory()() as session:
        district = await get_or_create_district_by_location(session, loc)

        user = None
        if tg_id:
            user = await session.scalar(select(User).where(User.telegram_id == tg_id))
            if user:
                user.district_id = district.id
                if body.set_as_home or user.home_district_id is None:
                    user.home_district_id = district.id
                await save_user_location(
                    session,
                    user.id,
                    district.id,
                    is_home=(user.home_district_id == district.id),
                )
                await session.commit()
                await session.refresh(user)

        is_home = False
        if user and user.home_district_id == district.id:
            is_home = True
        elif body.set_as_home:
            is_home = True

        home_name = "—"
        if user and user.home_district:
            home_name = user.home_district.name(lang).split(",")[0].strip()
        elif body.set_as_home:
            home_name = district.name(lang).split(",")[0].strip()

        return JSONResponse({
            "ok": True,
            "district": {
                "id": district.id,
                "name": district.name(lang),
                "short_name": district.name(lang).split(",")[0].strip(),
                "lat": district.lat,
                "lon": district.lon,
            },
            "is_home": is_home,
            "home_district_id": user.home_district_id if user else (district.id if body.set_as_home else None),
            "home_district_name": home_name,
        })


@miniapp_router.post("/api/miniapp/select-coords")
async def select_coords_district(
    request: Request,
    body: CoordsSelectRequest,
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Mini App GPS koordinatalari orqali shahar/tumanni aniqlash va saqlash."""
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, body.telegram_id, required=False)
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()

    loc = await reverse_geocode(body.lat, body.lon, settings.owm_api_key, lang=lang)
    async with get_session_factory()() as session:
        district = await get_or_create_district_by_location(session, loc)

        user = None
        if tg_id:
            user = await session.scalar(select(User).where(User.telegram_id == tg_id))
            if user:
                user.district_id = district.id
                if body.set_as_home or user.home_district_id is None:
                    user.home_district_id = district.id
                await save_user_location(
                    session,
                    user.id,
                    district.id,
                    is_home=(user.home_district_id == district.id),
                )
                await session.commit()
                await session.refresh(user)

        is_home = bool(user and user.home_district_id == district.id) or body.set_as_home
        home_name = (
            user.home_district.name(lang).split(",")[0].strip()
            if (user and user.home_district)
            else (district.name(lang).split(",")[0].strip() if body.set_as_home else "—")
        )
        return JSONResponse({
            "ok": True,
            "district": {
                "id": district.id,
                "name": district.name(lang),
                "short_name": district.name(lang).split(",")[0].strip(),
                "lat": district.lat,
                "lon": district.lon,
            },
            "is_home": is_home,
            "home_district_id": user.home_district_id if user else (district.id if body.set_as_home else None),
            "home_district_name": home_name,
        })


@miniapp_router.get("/api/miniapp/data")
async def get_miniapp_data(
    request: Request,
    district_id: int | None = Query(default=None),
    telegram_id: int | None = Query(default=None),
    start_param: str | None = Query(default=None),
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Mini App uchun to'liq ma'lumotlar to'plami (Havo + Ob-havo + Soatlik + Haftalik)."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    redis = getattr(request.app.state, "redis", None) or (get_memory_cache() if settings.lite_mode else None)
    provider = build_provider(settings)
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, telegram_id, required=False)

    async with get_session_factory()() as session:
        target_district: District | None = None

        if district_id is not None:
            target_district = await get_district(session, district_id)
        elif start_param:
            raw_sp = start_param.strip()
            sp_id = raw_sp[5:] if raw_sp.startswith("dist_") else raw_sp
            if sp_id.isdigit():
                target_district = await get_district(session, int(sp_id))
            else:
                target_district = await session.scalar(select(District).where(District.slug == raw_sp))

        user: User | None = None
        if tg_id is not None:
            user = await session.scalar(select(User).where(User.telegram_id == tg_id))
            if target_district is None and user:
                target_district = user.district or user.home_district

        has_user_selected = bool(
            district_id is not None or target_district is not None or (user and (user.district_id or user.home_district_id))
        )

        # Agar hali ham topilmasa, vaqtinchalik ko'rsatish uchun Toshkent/Chilonzor olamiz
        if target_district is None:
            target_district = await session.scalar(
                select(District).where(District.slug == "chilonzor")
            )
            if target_district is None:
                target_district = await session.scalar(select(District).order_by(District.id))

        if target_district is None:
            raise HTTPException(status_code=404, detail="Hududlar topilmadi")

        # Agar foydalanuvchi aniq hududni so'ragan bo'lsa, DB ga saqlaymiz
        if user and district_id is not None and user.district_id != target_district.id:
            user.district_id = target_district.id
            await session.commit()

        data = await get_miniapp_full_data(
            session=session,
            redis=redis,
            provider=provider,
            settings=settings,
            district=target_district,
            lang=lang,
        )
        data["has_selected_location"] = has_user_selected

        saved_locs_data = []
        if user:
            saved_records = await list_user_saved_locations(session, user.id)
            for rec in saved_records:
                d = rec.district
                saved_locs_data.append({
                    "district_id": d.id,
                    "id": d.id,
                    "name": d.name(lang),
                    "country": d.country or "",
                    "is_home": rec.is_home,
                    "lat": d.lat,
                    "lon": d.lon,
                    "slug": d.slug,
                })
        data["saved_locations"] = saved_locs_data

    await provider.aclose()
    return JSONResponse(data)


class LocationSaveRequest(BaseModel):
    telegram_id: int | None = None
    district_id: int
    is_home: bool = False
    custom_name: str | None = None


class LocationDeleteRequest(BaseModel):
    telegram_id: int | None = None
    district_id: int


@miniapp_router.post("/api/miniapp/locations/save")
async def save_location_api(request: Request, body: LocationSaveRequest) -> JSONResponse:
    tg_id = resolve_miniapp_telegram_id(request, body.telegram_id, required=True)
    assert tg_id is not None

    async with get_session_factory()() as session:
        user = await session.scalar(select(User).where(User.telegram_id == tg_id))
        if user is None:
            user = User(telegram_id=tg_id)
            session.add(user)
            await session.commit()
            await session.refresh(user)

        district = await get_district(session, body.district_id)
        if district is None:
            raise HTTPException(status_code=404, detail="Hudud topilmadi")

        is_home = body.is_home or (user.home_district_id is None)
        if is_home:
            user.home_district_id = district.id
        user.district_id = district.id

        await save_user_location(
            session,
            user.id,
            district.id,
            is_home=is_home,
            custom_name=body.custom_name,
        )
        await session.commit()
        return JSONResponse({"ok": True, "saved_district_id": district.id, "is_home": is_home})


@miniapp_router.post("/api/miniapp/locations/delete")
async def delete_location_api(request: Request, body: LocationDeleteRequest) -> JSONResponse:
    tg_id = resolve_miniapp_telegram_id(request, body.telegram_id, required=True)
    assert tg_id is not None

    async with get_session_factory()() as session:
        user = await session.scalar(select(User).where(User.telegram_id == tg_id))
        if user is None:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")

        ok = await remove_user_location(session, user.id, body.district_id)
        if user.home_district_id == body.district_id:
            user.home_district_id = None
        if user.district_id == body.district_id:
            saved = await list_user_saved_locations(session, user.id)
            user.district_id = saved[0].district_id if saved else user.home_district_id
        await session.commit()
        return JSONResponse({"ok": ok})


class UserSettingsUpdate(BaseModel):
    telegram_id: int | None = None
    language: str | None = None
    alert_enabled: bool | None = None
    daily_digest: bool | None = None
    digest_time: str | None = None
    timezone: str | None = None
    home_district_id: int | None = None
    district_id: int | None = None
    clear_home: bool = False


def _validate_timezone(tz_val: str | None) -> str | None:
    if tz_val is None:
        return None
    if tz_val == "auto":
        return "auto"
    try:
        ZoneInfo(tz_val)
        return tz_val
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Noto'g'ri vaqt mintaqasi") from exc


def _validate_digest_time(time_val: str | None) -> str | None:
    if time_val is None:
        return None
    parts = time_val.strip().split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        hh = int(parts[0])
        mm = int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    raise HTTPException(status_code=422, detail="Noto'g'ri vaqt formati (HH:MM)")


@miniapp_router.get("/api/miniapp/settings")
async def get_user_settings(
    request: Request,
    telegram_id: int | None = Query(default=None),
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Foydalanuvchi sozlamalarini olish."""
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, telegram_id, required=True)
    assert tg_id is not None

    async with get_session_factory()() as session:
        user = await session.scalar(select(User).where(User.telegram_id == tg_id))
        if not user:
            return JSONResponse({
                "telegram_id": tg_id,
                "language": lang,
                "alert_enabled": True,
                "daily_digest": False,
                "digest_time": "07:00",
                "timezone": "auto",
                "district_id": None,
                "district_name": "—",
                "home_district_id": None,
                "home_district_name": "—",
                "has_selected_location": False,
            })

        home_name = user.home_district.name(lang).split(",")[0].strip() if user.home_district else "—"
        dist_name = user.district.name(lang).split(",")[0].strip() if user.district else "—"
        return JSONResponse({
            "telegram_id": user.telegram_id,
            "language": user.language or lang,
            "alert_enabled": user.alert_enabled,
            "daily_digest": user.daily_digest,
            "digest_time": user.digest_time or "07:00",
            "timezone": getattr(user, "timezone", "auto") or "auto",
            "district_id": user.district_id,
            "district_name": dist_name,
            "home_district_id": user.home_district_id,
            "home_district_name": home_name,
            "has_selected_location": bool(user.district_id or user.home_district_id),
        })


@miniapp_router.post("/api/miniapp/settings")
async def update_user_settings(
    request: Request,
    body: UserSettingsUpdate,
    lang: str = Query(default="uz"),
) -> JSONResponse:
    """Foydalanuvchi sozlamalarini yangilash."""
    lang = _normalize_lang(lang)
    tg_id = resolve_miniapp_telegram_id(request, body.telegram_id, required=True)
    assert tg_id is not None

    valid_tz = _validate_timezone(body.timezone)
    valid_digest_time = _validate_digest_time(body.digest_time)
    valid_lang = _normalize_lang(body.language) if body.language is not None else lang

    async with get_session_factory()() as session:
        user = await session.scalar(select(User).where(User.telegram_id == tg_id))
        if not user:
            user = User(
                telegram_id=tg_id,
                language=valid_lang,
                alert_enabled=body.alert_enabled if body.alert_enabled is not None else True,
                daily_digest=body.daily_digest if body.daily_digest is not None else False,
                digest_time=valid_digest_time or "07:00",
                timezone=valid_tz or "auto",
                district_id=body.district_id,
                home_district_id=body.home_district_id,
            )
            session.add(user)
        else:
            if body.language in ("uz", "ru", "en"):
                user.language = body.language
            if body.alert_enabled is not None:
                user.alert_enabled = body.alert_enabled
            if body.daily_digest is not None:
                user.daily_digest = body.daily_digest
            if valid_digest_time is not None:
                user.digest_time = valid_digest_time
            if valid_tz is not None:
                user.timezone = valid_tz
            if body.district_id is not None:
                user.district_id = body.district_id
            if body.clear_home:
                user.home_district_id = None
            elif body.home_district_id is not None:
                dist = await get_district(session, body.home_district_id)
                if dist is not None:
                    user.home_district_id = dist.id
                    await save_user_location(session, user.id, dist.id, is_home=True)

        await session.commit()
        user = await session.scalar(select(User).where(User.telegram_id == tg_id))
        home_name = user.home_district.name(lang).split(",")[0].strip() if (user and user.home_district) else "—"
        dist_name = user.district.name(lang).split(",")[0].strip() if (user and user.district) else "—"
        return JSONResponse({
            "ok": True,
            "settings": {
                "telegram_id": user.telegram_id if user else tg_id,
                "language": (user.language if user else valid_lang),
                "alert_enabled": user.alert_enabled if user else True,
                "daily_digest": user.daily_digest if user else False,
                "digest_time": user.digest_time if user else "07:00",
                "timezone": getattr(user, "timezone", "auto") if user else "auto",
                "district_id": user.district_id if user else None,
                "district_name": dist_name,
                "home_district_id": user.home_district_id if user else None,
                "home_district_name": home_name,
                "has_selected_location": bool(user and (user.district_id or user.home_district_id)),
            },
        })


@miniapp_router.get("/favicon.ico")
async def favicon() -> Response:
    """Brauzerlar uchun favicon 404 logini oldini olish."""
    return Response(status_code=204)


@miniapp_router.get("/app", response_class=HTMLResponse)
@miniapp_router.get("/miniapp", response_class=HTMLResponse)
async def serve_miniapp_html(request: Request) -> HTMLResponse:
    """Apple Weather uslubidagi zamonaviy Telegram Mini App bosh sahifasi."""
    html_content = _build_miniapp_html()
    return HTMLResponse(content=html_content)


def _build_miniapp_html() -> str:
    """Mini App bitta yaxlit HTML/CSS/JS sahifa sifatida (Render va Telegram uchun maksimal tezkor)."""
    return r"""<!DOCTYPE html>
<html lang="uz" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>Havo & Ob-havo</title>
    <link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>🌤</text></svg>">
    <!-- Telegram WebApp SDK -->
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <!-- Google Fonts: Plus Jakarta Sans (display=swap so text renders instantly) -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">

    <style>
        :root {
            --tg-safe-top: 0px;
            --tg-safe-bottom: 0px;
        }
        *, *::before, *::after {
            box-sizing: border-box;
            border-width: 0;
            border-style: solid;
            border-color: rgba(255, 255, 255, 0.15);
            -webkit-tap-highlight-color: transparent;
            user-select: none;
        }
        html { line-height: 1.5; -webkit-text-size-adjust: 100%; }
        body {
            margin: 0;
            font-family: 'Plus Jakarta Sans', system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
            transition: background 0.7s cubic-bezier(0.4, 0, 0.2, 1);
            min-height: 100vh;
            overflow-x: hidden;
            padding-top: var(--tg-safe-top);
            padding-bottom: calc(3rem + var(--tg-safe-bottom));
        }
        h1, h2, h3, p { margin: 0; }
        button, input, select {
            font-family: inherit;
            font-size: 100%;
            color: inherit;
            background-color: transparent;
            margin: 0;
            padding: 0;
        }
        button { cursor: pointer; }
        input { user-select: text; -webkit-user-select: text; }
        svg { display: block; vertical-align: middle; }

        /* Glass & Theme Components */
        .glass-card {
            background: rgba(255, 255, 255, 0.12);
            backdrop-filter: blur(28px);
            -webkit-backdrop-filter: blur(28px);
            border: 1px solid rgba(255, 255, 255, 0.18);
            box-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.18);
            border-radius: 1.5rem;
        }
        .glass-pill {
            background: rgba(255, 255, 255, 0.15);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid rgba(255, 255, 255, 0.25);
        }
        .hide-scrollbar::-webkit-scrollbar { display: none; }
        .hide-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }

        /* Dynamic Weather Themes */
        .theme-clear-day {
            background: radial-gradient(circle at 50% 10%, #38bdf8 0%, #0284c7 45%, #0369a1 100%);
        }
        .theme-clear-night {
            background: radial-gradient(circle at 50% 15%, #1e1b4b 0%, #0f172a 50%, #020617 100%);
        }
        .theme-clouds {
            background: radial-gradient(circle at 50% 10%, #64748b 0%, #475569 50%, #1e293b 100%);
        }
        .theme-rain {
            background: radial-gradient(circle at 50% 10%, #334155 0%, #1e293b 50%, #0f172a 100%);
        }
        .theme-fog {
            background: radial-gradient(circle at 50% 10%, #71717a 0%, #52525b 50%, #27272a 100%);
        }

        /* Animations */
        @keyframes spin-once {
            from { transform: rotate(0deg); }
            to { transform: rotate(360deg); }
        }
        @keyframes spin {
            to { transform: rotate(360deg); }
        }
        @keyframes pulse {
            50% { opacity: 0.5; }
        }
        .spin-anim { animation: spin-once 0.6s ease-in-out; }
        .animate-spin { animation: spin 1s linear infinite; }
        .animate-pulse { animation: pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite; }

        /* Accessibility & Helpers */
        .sr-only {
            position: absolute;
            width: 1px;
            height: 1px;
            padding: 0;
            margin: -1px;
            overflow: hidden;
            clip: rect(0, 0, 0, 0);
            white-space: nowrap;
            border-width: 0;
        }
        .antialiased { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; }
        .select-none { -webkit-user-select: none; user-select: none; }
        .scroll-smooth { scroll-behavior: smooth; }
        .cursor-pointer { cursor: pointer; }
        .pointer-events-none { pointer-events: none; }

        /* Layout & Positioning */
        .fixed { position: fixed; }
        .absolute { position: absolute; }
        .relative { position: relative; }
        .inset-0 { inset: 0; }
        .top-1\/2 { top: 50%; }
        .top-2\.5 { top: 0.625rem; }
        .top-3 { top: 0.75rem; }
        .-top-1 { top: -0.25rem; }
        .-top-32 { top: -8rem; }
        .right-0 { right: 0; }
        .right-3 { right: 0.75rem; }
        .left-1\/2 { left: 50%; }
        .z-0 { z-index: 0; }
        .z-10 { z-index: 10; }
        .z-20 { z-index: 20; }
        .z-50 { z-index: 50; }

        /* Display & Flex / Grid */
        .inline-block { display: inline-block; }
        .flex { display: flex; }
        .inline-flex { display: inline-flex; }
        .grid { display: grid; }
        .hidden { display: none !important; }
        .flex-col { flex-direction: column; }
        .flex-1 { flex: 1 1 0%; }
        .flex-shrink-0 { flex-shrink: 0; }
        .items-start { align-items: flex-start; }
        .items-end { align-items: flex-end; }
        .items-center { align-items: center; }
        .items-baseline { align-items: baseline; }
        .justify-center { justify-content: center; }
        .justify-between { justify-content: space-between; }
        .grid-cols-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        .grid-cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }

        /* Gaps */
        .gap-0\.5 { gap: 0.125rem; }
        .gap-1 { gap: 0.25rem; }
        .gap-1\.5 { gap: 0.375rem; }
        .gap-2 { gap: 0.5rem; }
        .gap-2\.5 { gap: 0.625rem; }
        .gap-3 { gap: 0.75rem; }
        .gap-4 { gap: 1rem; }

        /* Sizing */
        .w-2 { width: 0.5rem; }
        .w-2\.5 { width: 0.625rem; }
        .w-3 { width: 0.75rem; }
        .w-3\.5 { width: 0.875rem; }
        .w-4 { width: 1rem; }
        .w-5 { width: 1.25rem; }
        .w-6 { width: 1.5rem; }
        .w-7 { width: 1.75rem; }
        .w-8 { width: 2rem; }
        .w-10 { width: 2.5rem; }
        .w-16 { width: 4rem; }
        .w-20 { width: 5rem; }
        .w-24 { width: 6rem; }
        .w-32 { width: 8rem; }
        .w-36 { width: 9rem; }
        .w-96 { width: 24rem; }
        .w-\[68px\] { width: 68px; }
        .w-full { width: 100%; }
        .max-w-\[50\%\] { max-width: 50%; }
        .max-w-md { max-width: 28rem; }

        .h-px { height: 1px; }
        .h-1\.5 { height: 0.375rem; }
        .h-2 { height: 0.5rem; }
        .h-2\.5 { height: 0.625rem; }
        .h-3 { height: 0.75rem; }
        .h-3\.5 { height: 0.875rem; }
        .h-4 { height: 1rem; }
        .h-5 { height: 1.25rem; }
        .h-6 { height: 1.5rem; }
        .h-7 { height: 1.75rem; }
        .h-8 { height: 2rem; }
        .h-20 { height: 5rem; }
        .h-24 { height: 6rem; }
        .h-36 { height: 9rem; }
        .h-96 { height: 24rem; }
        .h-full { height: 100%; }
        .max-h-\[85vh\] { max-height: 85vh; }
        .max-h-\[88vh\] { max-height: 88vh; }

        /* Spacing */
        .mx-auto { margin-left: auto; margin-right: auto; }
        .mx-3 { margin-left: 0.75rem; margin-right: 0.75rem; }
        .my-0\.5 { margin-top: 0.125rem; margin-bottom: 0.125rem; }
        .my-1 { margin-top: 0.25rem; margin-bottom: 0.25rem; }
        .mt-0\.5 { margin-top: 0.125rem; }
        .mt-1 { margin-top: 0.25rem; }
        .mt-1\.5 { margin-top: 0.375rem; }
        .mt-3 { margin-top: 0.75rem; }
        .mr-2 { margin-right: 0.5rem; }
        .mb-1 { margin-bottom: 0.25rem; }
        .mb-1\.5 { margin-bottom: 0.375rem; }
        .mb-2 { margin-bottom: 0.5rem; }
        .mb-3 { margin-bottom: 0.75rem; }

        .p-0 { padding: 0; }
        .p-1 { padding: 0.25rem; }
        .p-1\.5 { padding: 0.375rem; }
        .p-2 { padding: 0.5rem; }
        .p-2\.5 { padding: 0.625rem; }
        .p-3 { padding: 0.75rem; }
        .p-3\.5 { padding: 0.875rem; }
        .p-4 { padding: 1rem; }
        .p-5 { padding: 1.25rem; }
        .px-1 { padding-left: 0.25rem; padding-right: 0.25rem; }
        .px-1\.5 { padding-left: 0.375rem; padding-right: 0.375rem; }
        .px-2 { padding-left: 0.5rem; padding-right: 0.5rem; }
        .px-2\.5 { padding-left: 0.625rem; padding-right: 0.625rem; }
        .px-3 { padding-left: 0.75rem; padding-right: 0.75rem; }
        .px-3\.5 { padding-left: 0.875rem; padding-right: 0.875rem; }
        .px-4 { padding-left: 1rem; padding-right: 1rem; }
        .py-0\.5 { padding-top: 0.125rem; padding-bottom: 0.125rem; }
        .py-1 { padding-top: 0.25rem; padding-bottom: 0.25rem; }
        .py-1\.5 { padding-top: 0.375rem; padding-bottom: 0.375rem; }
        .py-2 { padding-top: 0.5rem; padding-bottom: 0.5rem; }
        .py-2\.5 { padding-top: 0.625rem; padding-bottom: 0.625rem; }
        .py-3 { padding-top: 0.75rem; padding-bottom: 0.75rem; }
        .py-8 { padding-top: 2rem; padding-bottom: 2rem; }
        .pt-0\.5 { padding-top: 0.125rem; }
        .pt-1 { padding-top: 0.25rem; }
        .pt-2 { padding-top: 0.5rem; }
        .pt-3 { padding-top: 0.75rem; }
        .pr-3 { padding-right: 0.75rem; }
        .pr-9 { padding-right: 2.25rem; }
        .pb-1 { padding-bottom: 0.25rem; }
        .pb-1\.5 { padding-bottom: 0.375rem; }
        .pb-2 { padding-bottom: 0.5rem; }
        .pb-3 { padding-bottom: 0.75rem; }

        /* Overflow */
        .overflow-hidden { overflow: hidden; }
        .overflow-visible { overflow: visible; }
        .overflow-x-auto { overflow-x: auto; }
        .overflow-y-auto { overflow-y: auto; }

        /* Typography */
        .font-sans { font-family: 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif; }
        .font-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }
        .text-\[8px\] { font-size: 8px; line-height: 1.2; }
        .text-\[9px\] { font-size: 9px; line-height: 1.25; }
        .text-\[10px\] { font-size: 10px; line-height: 1.3; }
        .text-\[11px\] { font-size: 11px; line-height: 1.35; }
        .text-xs { font-size: 0.75rem; line-height: 1rem; }
        .text-sm { font-size: 0.875rem; line-height: 1.25rem; }
        .text-base { font-size: 1rem; line-height: 1.5rem; }
        .text-xl { font-size: 1.25rem; line-height: 1.75rem; }
        .text-2xl { font-size: 1.5rem; line-height: 2rem; }
        .text-4xl { font-size: 2.25rem; line-height: 2.5rem; }
        .text-5xl { font-size: 3rem; line-height: 1; }
        .text-7xl { font-size: 4.5rem; line-height: 1; }
        .font-normal { font-weight: 400; }
        .font-medium { font-weight: 500; }
        .font-semibold { font-weight: 600; }
        .font-bold { font-weight: 700; }
        .font-extrabold { font-weight: 800; }
        .font-black { font-weight: 900; }
        .uppercase { text-transform: uppercase; }
        .tracking-tight { letter-spacing: -0.025em; }
        .tracking-wide { letter-spacing: 0.025em; }
        .tracking-wider { letter-spacing: 0.05em; }
        .leading-tight { line-height: 1.25; }
        .leading-snug { line-height: 1.375; }
        .leading-relaxed { line-height: 1.625; }
        .text-left { text-align: left; }
        .text-center { text-align: center; }
        .text-right { text-align: right; }
        .truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

        /* Text Colors */
        .text-white { color: #ffffff; }
        .text-white\/30 { color: rgba(255, 255, 255, 0.30); }
        .text-white\/40 { color: rgba(255, 255, 255, 0.40); }
        .text-white\/45 { color: rgba(255, 255, 255, 0.45); }
        .text-white\/50 { color: rgba(255, 255, 255, 0.50); }
        .text-white\/60 { color: rgba(255, 255, 255, 0.60); }
        .text-white\/70 { color: rgba(255, 255, 255, 0.70); }
        .text-white\/80 { color: rgba(255, 255, 255, 0.80); }
        .text-white\/85 { color: rgba(255, 255, 255, 0.85); }
        .text-white\/90 { color: rgba(255, 255, 255, 0.90); }
        .text-sky-200 { color: #bae6fd; }
        .text-sky-300 { color: #7dd3fc; }
        .text-sky-400 { color: #38bdf8; }
        .text-cyan-300 { color: #67e8f9; }
        .text-emerald-300 { color: #6ee7b7; }
        .text-emerald-400 { color: #34d399; }
        .text-amber-200 { color: #fde68a; }
        .text-amber-200\/80 { color: rgba(253, 230, 138, 0.80); }
        .text-amber-300 { color: #fcd34d; }
        .text-amber-400 { color: #fbbf24; }
        .text-violet-300 { color: #c4b5fd; }
        .text-rose-100 { color: #ffe4e6; }
        .text-rose-400 { color: #fb7185; }
        .placeholder-white\/40::placeholder { color: rgba(255, 255, 255, 0.40); }
        .hover\:text-white:hover { color: #ffffff; }
        .hover\:text-red-300:hover { color: #fca5a5; }

        /* Background Colors & Gradients */
        .bg-white { background-color: #ffffff; }
        .bg-white\/5 { background-color: rgba(255, 255, 255, 0.05); }
        .bg-white\/10 { background-color: rgba(255, 255, 255, 0.10); }
        .bg-white\/15 { background-color: rgba(255, 255, 255, 0.15); }
        .bg-white\/20 { background-color: rgba(255, 255, 255, 0.20); }
        .bg-white\/25 { background-color: rgba(255, 255, 255, 0.25); }
        .bg-white\/35 { background-color: rgba(255, 255, 255, 0.35); }
        .bg-black\/15 { background-color: rgba(0, 0, 0, 0.15); }
        .bg-black\/60 { background-color: rgba(0, 0, 0, 0.60); }
        .bg-slate-800 { background-color: #1e293b; }
        .bg-slate-900 { background-color: #0f172a; }
        .bg-slate-900\/90 { background-color: rgba(15, 23, 42, 0.90); }
        .bg-slate-900\/95 { background-color: rgba(15, 23, 42, 0.95); }
        .bg-sky-400 { background-color: #38bdf8; }
        .bg-sky-400\/30 { background-color: rgba(56, 189, 248, 0.30); }
        .bg-sky-500\/20 { background-color: rgba(14, 165, 233, 0.20); }
        .bg-sky-600 { background-color: #0284c7; }
        .bg-sky-600\/40 { background-color: rgba(2, 132, 199, 0.40); }
        .bg-emerald-500\/30 { background-color: rgba(16, 185, 129, 0.30); }
        .bg-amber-300 { background-color: #fcd34d; }
        .bg-amber-400\/25 { background-color: rgba(251, 191, 36, 0.25); }
        .bg-amber-400\/30 { background-color: rgba(251, 191, 36, 0.30); }
        .bg-amber-500\/20 { background-color: rgba(245, 158, 11, 0.20); }
        .bg-rose-950\/50 { background-color: rgba(76, 5, 25, 0.50); }
        .hover\:bg-white\/10:hover { background-color: rgba(255, 255, 255, 0.10); }
        .hover\:bg-white\/15:hover { background-color: rgba(255, 255, 255, 0.15); }
        .hover\:bg-white\/20:hover { background-color: rgba(255, 255, 255, 0.20); }
        .hover\:bg-white\/25:hover { background-color: rgba(255, 255, 255, 0.25); }
        .hover\:bg-sky-500\/30:hover { background-color: rgba(14, 165, 233, 0.30); }
        .hover\:bg-sky-500\/40:hover { background-color: rgba(14, 165, 233, 0.40); }
        .hover\:bg-sky-600\/60:hover { background-color: rgba(2, 132, 199, 0.60); }
        .hover\:bg-amber-500\/40:hover { background-color: rgba(245, 158, 11, 0.40); }
        .hover\:bg-red-500\/20:hover { background-color: rgba(239, 68, 68, 0.20); }

        .bg-gradient-to-r { background-image: linear-gradient(to right, var(--tw-gradient-stops)); }
        .from-green-400 {
            --tw-gradient-from: #4ade80;
            --tw-gradient-to: rgba(74, 222, 128, 0);
            --tw-gradient-stops: var(--tw-gradient-from), var(--tw-gradient-to);
        }
        .via-yellow-400 {
            --tw-gradient-to: rgba(250, 204, 21, 0);
            --tw-gradient-stops: var(--tw-gradient-from), #facc15, var(--tw-gradient-to);
        }
        .to-violet-500 { --tw-gradient-to: #8b5cf6; }
        .from-sky-400 {
            --tw-gradient-from: #38bdf8;
            --tw-gradient-to: rgba(56, 189, 248, 0);
            --tw-gradient-stops: var(--tw-gradient-from), var(--tw-gradient-to);
        }
        .via-amber-300 {
            --tw-gradient-to: rgba(252, 211, 77, 0);
            --tw-gradient-stops: var(--tw-gradient-from), #fcd34d, var(--tw-gradient-to);
        }
        .to-orange-400 { --tw-gradient-to: #fb923c; }
        .from-amber-500\/20 {
            --tw-gradient-from: rgba(245, 158, 11, 0.20);
            --tw-gradient-to: rgba(245, 158, 11, 0);
            --tw-gradient-stops: var(--tw-gradient-from), var(--tw-gradient-to);
        }
        .via-sky-600\/20 {
            --tw-gradient-to: rgba(2, 132, 199, 0);
            --tw-gradient-stops: var(--tw-gradient-from), rgba(2, 132, 199, 0.20), var(--tw-gradient-to);
        }
        .to-indigo-600\/20 { --tw-gradient-to: rgba(79, 70, 229, 0.20); }

        /* Borders & Radius */
        .rounded { border-radius: 0.25rem; }
        .rounded-lg { border-radius: 0.5rem; }
        .rounded-xl { border-radius: 0.75rem; }
        .rounded-2xl { border-radius: 1rem; }
        .rounded-t-3xl { border-top-left-radius: 1.5rem; border-top-right-radius: 1.5rem; }
        .rounded-full { border-radius: 9999px; }

        .border { border-width: 1px; }
        .border-t { border-top-width: 1px; }
        .border-b { border-bottom-width: 1px; }
        .border-white\/5 { border-color: rgba(255, 255, 255, 0.05); }
        .border-white\/10 { border-color: rgba(255, 255, 255, 0.10); }
        .border-white\/15 { border-color: rgba(255, 255, 255, 0.15); }
        .border-white\/20 { border-color: rgba(255, 255, 255, 0.20); }
        .border-white\/35 { border-color: rgba(255, 255, 255, 0.35); }
        .border-sky-400\/35 { border-color: rgba(56, 189, 248, 0.35); }
        .border-sky-400\/40 { border-color: rgba(56, 189, 248, 0.40); }
        .border-sky-400\/50 { border-color: rgba(56, 189, 248, 0.50); }
        .border-emerald-400\/30 { border-color: rgba(52, 211, 153, 0.30); }
        .border-amber-300\/30 { border-color: rgba(252, 211, 77, 0.30); }
        .border-amber-400\/40 { border-color: rgba(251, 191, 36, 0.40); }
        .border-rose-400\/40 { border-color: rgba(251, 113, 133, 0.40); }
        .focus\:border-sky-400:focus { border-color: #38bdf8; }
        .focus\:outline-none:focus, .peer:focus ~ .peer-focus\:outline-none { outline: 2px solid transparent; outline-offset: 2px; }
        .divide-y.divide-white\/10 > :not([hidden]) ~ :not([hidden]) {
            border-top-width: 1px;
            border-color: rgba(255, 255, 255, 0.10);
        }

        /* Opacity */
        .opacity-0 { opacity: 0; }
        .opacity-25 { opacity: 0.25; }
        .opacity-40 { opacity: 0.40; }
        .opacity-70 { opacity: 0.70; }
        .opacity-75 { opacity: 0.75; }
        .opacity-100 { opacity: 1; }

        /* Effects: Shadows, Blur, Backdrop Blur, Rings */
        .shadow-sm { box-shadow: 0 1px 2px 0 rgba(0, 0, 0, 0.05); }
        .shadow { box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.10), 0 1px 2px -1px rgba(0, 0, 0, 0.10); }
        .shadow-md { box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.10), 0 2px 4px -2px rgba(0, 0, 0, 0.10); }
        .shadow-lg { box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.10), 0 4px 6px -4px rgba(0, 0, 0, 0.10); }
        .shadow-2xl { box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25); }
        .shadow-amber-500\/5 { --tw-shadow-color: rgba(245, 158, 11, 0.05); }
        .ring-2.ring-white\/50.shadow-\[0_0_10px_rgba\(255\,255\,255\,0\.9\)\] {
            box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.50), 0 0 10px rgba(255, 255, 255, 0.9);
        }
        .ring-2 { box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.50); }
        .ring-white\/50 { --tw-ring-color: rgba(255, 255, 255, 0.50); }
        .shadow-\[0_0_10px_rgba\(255\,255\,255\,0\.9\)\] { box-shadow: 0 0 10px rgba(255, 255, 255, 0.9); }
        .drop-shadow-sm { filter: drop-shadow(0 1px 1px rgba(0, 0, 0, 0.05)); }
        .blur-3xl { filter: blur(64px); }
        .backdrop-blur-sm { backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px); }
        .backdrop-blur-md { backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); }
        .backdrop-blur-2xl { backdrop-filter: blur(40px); -webkit-backdrop-filter: blur(40px); }

        /* Composable Transforms */
        .transform,
        .-translate-x-1\/2,
        .-translate-y-1\/2,
        .-translate-y-4,
        .translate-y-0,
        .translate-y-full,
        .-rotate-90,
        .rotate-180,
        .hover\:scale-105,
        .active\:scale-90,
        .active\:scale-95,
        .active\:scale-98 {
            transform: translate3d(var(--tw-translate-x, 0), var(--tw-translate-y, 0), 0)
                       rotate(var(--tw-rotate, 0deg))
                       scaleX(var(--tw-scale-x, 1))
                       scaleY(var(--tw-scale-y, 1));
        }
        .-translate-x-1\/2 { --tw-translate-x: -50%; }
        .-translate-y-1\/2 { --tw-translate-y: -50%; }
        .-translate-y-4 { --tw-translate-y: -1rem; }
        .translate-y-0 { --tw-translate-y: 0px; }
        .translate-y-full { --tw-translate-y: 100%; }
        .-rotate-90 { --tw-rotate: -90deg; }
        .rotate-180 { --tw-rotate: 180deg; }
        .hover\:scale-105:hover { --tw-scale-x: 1.05; --tw-scale-y: 1.05; }
        .active\:scale-90:active { --tw-scale-x: 0.90; --tw-scale-y: 0.90; }
        .active\:scale-95:active { --tw-scale-x: 0.95; --tw-scale-y: 0.95; }
        .active\:scale-98:active { --tw-scale-x: 0.98; --tw-scale-y: 0.98; }

        /* Transitions (duration/easing placed after transition-* so they override default 150ms) */
        .transition {
            transition-property: color, background-color, border-color, text-decoration-color, fill, stroke, opacity, box-shadow, transform, filter, backdrop-filter;
            transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);
            transition-duration: 150ms;
        }
        .transition-all {
            transition-property: all;
            transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);
            transition-duration: 150ms;
        }
        .transition-opacity {
            transition-property: opacity;
            transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);
            transition-duration: 150ms;
        }
        .transition-transform {
            transition-property: transform;
            transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);
            transition-duration: 150ms;
        }
        .duration-200 { transition-duration: 200ms; }
        .duration-300 { transition-duration: 300ms; }
        .duration-700 { transition-duration: 700ms; }
        .duration-1000 { transition-duration: 1000ms; }
        .ease-out { transition-timing-function: cubic-bezier(0, 0, 0.2, 1); }

        /* Toggle Switch (Peer + ::after) */
        .after\:content-\[\'\'\]::after { content: ''; }
        .after\:absolute::after { position: absolute; }
        .after\:top-\[2px\]::after { top: 2px; }
        .after\:left-\[2px\]::after { left: 2px; }
        .after\:h-4::after { height: 1rem; }
        .after\:w-4::after { width: 1rem; }
        .after\:rounded-full::after { border-radius: 9999px; }
        .after\:bg-white::after { background-color: #ffffff; }
        .after\:transition-all::after {
            transition-property: all;
            transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);
            transition-duration: 150ms;
        }
        .peer:checked ~ .peer-checked\:bg-emerald-500 { background-color: #10b981; }
        .peer:checked ~ .peer-checked\:after\:border-white::after { border-color: #ffffff; }
        .peer:checked ~ .peer-checked\:after\:translate-x-full::after { transform: translateX(100%); }

        /* Responsive (sm: >= 640px) */
        @media (min-width: 640px) {
            .sm\:items-center { align-items: center; }
            .sm\:p-4 { padding: 1rem; }
            .sm\:rounded-3xl { border-radius: 1.5rem; }
        }
    </style>
</head>
<body class="theme-clear-day text-white antialiased transition-all">

    <!-- Floating Refresh / Loading Indicator Pill -->
    <div id="topLoadingIndicator" class="fixed top-2.5 left-1/2 -translate-x-1/2 z-50 bg-slate-900/90 border border-sky-400/40 text-sky-200 px-3.5 py-1 rounded-full shadow-lg backdrop-blur-md text-xs font-semibold flex items-center gap-1.5 transition-all duration-300 opacity-0 pointer-events-none -translate-y-4">
        <svg class="animate-spin w-3.5 h-3.5 text-sky-400" viewBox="0 0 24 24" fill="none">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
        </svg>
        <span id="lblLoadingIndicatorText">Yangilanmoqda...</span>
    </div>

    <!-- Ambient Glow FX -->
    <div class="fixed inset-0 pointer-events-none overflow-hidden z-0">
        <div id="ambientGlow" class="absolute -top-32 left-1/2 -translate-x-1/2 w-96 h-96 bg-white/20 rounded-full blur-3xl transition-all duration-1000"></div>
    </div>

    <!-- Main Container -->
    <div class="relative z-10 max-w-md mx-auto px-4 pt-3 flex flex-col gap-4">

        <!-- Top Navigation Bar -->
        <header class="flex items-center justify-between pt-1">
            <!-- District Selector Button -->
            <button onclick="openDistrictModal()" class="glass-pill px-3.5 py-1.5 rounded-full flex items-center gap-1.5 active:scale-95 transition text-sm font-semibold shadow-sm max-w-[50%]">
                <span id="currentDistrictIcon" class="w-4 h-4 text-rose-400 flex items-center justify-center flex-shrink-0">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M12 21c-4-4.5-7-8.5-7-12a7 7 0 0 1 14 0c0 3.5-3 7.5-7 12z"/><circle cx="12" cy="9" r="2.5" fill="currentColor"/></svg>
                </span>
                <span id="currentDistrictName" class="truncate font-semibold">Yuklanmoqda...</span>
                <svg class="w-3.5 h-3.5 opacity-70 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"></path></svg>
            </button>

            <!-- Actions: Lang Switcher, Refresh & Settings -->
            <div class="flex items-center gap-2">
                <!-- Language Selector Dropdown -->
                <div class="relative" id="langMenuContainer">
                    <button onclick="toggleLangMenu(event)" id="langDropdownBtn" class="glass-pill px-3 py-1.5 rounded-full flex items-center gap-1.5 text-xs font-bold active:scale-95 transition shadow-sm">
                        <span class="w-3.5 h-3.5 text-sky-300 flex items-center justify-center flex-shrink-0">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14.5 14.5 0 0 1 0 18a14.5 14.5 0 0 1 0-18z"/></svg>
                        </span>
                        <span id="currentLangLabel">UZ</span>
                        <svg class="w-3 h-3 opacity-70 transform transition-transform duration-200" id="langChevron" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"></path>
                        </svg>
                    </button>

                    <!-- Language Popup Dropdown -->
                    <div id="langDropdownMenu" class="absolute right-0 mt-1.5 w-36 bg-slate-900/95 border border-white/20 p-1.5 rounded-2xl hidden z-50 shadow-2xl backdrop-blur-2xl flex flex-col gap-0.5">
                        <button onclick="selectLang('uz')" class="flex items-center justify-between w-full px-2.5 py-1.5 rounded-xl text-xs font-semibold hover:bg-white/15 transition text-left">
                            <span class="flex items-center gap-2 font-bold text-white"><span class="text-sky-300 font-mono text-[10px] px-1 py-0.5 bg-white/10 rounded">UZ</span> <span>O'zbekcha</span></span>
                            <span id="checkUz" class="text-sky-300 font-bold">✓</span>
                        </button>
                        <button onclick="selectLang('ru')" class="flex items-center justify-between w-full px-2.5 py-1.5 rounded-xl text-xs font-semibold hover:bg-white/15 transition text-left">
                            <span class="flex items-center gap-2 font-bold text-white"><span class="text-sky-300 font-mono text-[10px] px-1 py-0.5 bg-white/10 rounded">RU</span> <span>Русский</span></span>
                            <span id="checkRu" class="text-sky-300 font-bold hidden">✓</span>
                        </button>
                        <button onclick="selectLang('en')" class="flex items-center justify-between w-full px-2.5 py-1.5 rounded-xl text-xs font-semibold hover:bg-white/15 transition text-left">
                            <span class="flex items-center gap-2 font-bold text-white"><span class="text-sky-300 font-mono text-[10px] px-1 py-0.5 bg-white/10 rounded">EN</span> <span>English</span></span>
                            <span id="checkEn" class="text-sky-300 font-bold hidden">✓</span>
                        </button>
                    </div>
                </div>

                <!-- Refresh Button -->
                <button onclick="refreshData()" id="refreshBtn" class="glass-pill w-8 h-8 rounded-full flex items-center justify-center active:scale-90 transition" title="Yangilash">
                    <svg class="w-4 h-4 text-white/90" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
                </button>

                <!-- Settings Button -->
                <button onclick="openSettingsModal()" id="settingsBtn" class="glass-pill w-8 h-8 rounded-full flex items-center justify-center active:scale-90 transition shadow-sm" title="Sozlamalar">
                    <svg class="w-4 h-4 text-white/90" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"></path>
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"></path>
                    </svg>
                </button>
            </div>
        </header>

        <!-- Error / Retry Banner -->
        <div id="dataErrorBanner" class="hidden glass-card p-3.5 border border-rose-400/40 bg-rose-950/50 flex items-center justify-between gap-3">
            <div class="text-xs text-rose-100 leading-snug" id="dataErrorText">Ma'lumotlarni yuklashda xatolik yuz berdi</div>
            <button onclick="refreshData()" id="btnRetryData" class="px-3 py-1.5 rounded-xl bg-white/15 hover:bg-white/25 text-xs font-bold text-white flex-shrink-0 active:scale-95 transition">Qayta urinish</button>
        </div>

        <!-- Hero Weather Section -->
        <section class="text-center pt-2 pb-1 flex flex-col items-center">
            <div id="weatherIconHero" class="w-24 h-24 mb-1 select-none transform hover:scale-105 transition-transform duration-300 flex items-center justify-center">
                <!-- Dynamically populated 3D Weather Icon -->
            </div>
            <h1 id="weatherTemp" class="text-7xl font-extrabold tracking-tight drop-shadow-sm font-sans flex items-start justify-center">
                <span>--</span><span class="text-4xl font-normal mt-1 text-white/80">°</span>
            </h1>
            <p id="weatherCondition" class="text-xl font-medium mt-0.5 text-white/90">Yuklanmoqda...</p>
            <div class="flex items-center gap-3 text-sm font-medium mt-1 text-white/80">
                <span id="tempRange">Maks: --° • Min: --°</span>
                <span>•</span>
                <span id="feelsLike">Tuyulishi: --°</span>
            </div>
        </section>

        <!-- AQI (Air Quality Index) Apple Card -->
        <section class="glass-card p-5 relative overflow-hidden">
            <div class="flex items-center justify-between pb-3 border-b border-white/10">
                <div class="flex items-center gap-2">
                    <span class="w-4 h-4 text-emerald-400 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" class="w-full h-full"><path d="M4 20 C6 14 11 9 19 5 C19 13 14 18 8 20 Z" fill="#10B981" stroke="#34D399" stroke-width="1.5"/><path d="M7 17 C10 13 13 10 17 7" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round" opacity="0.8"/></svg>
                    </span>
                    <span class="text-xs uppercase tracking-wider font-bold text-white/80" id="tAqiTitle">Havo Sifati (AQI)</span>
                </div>
                <div class="flex items-center gap-1.5 text-xs text-white/70">
                    <span id="lblUpdatedAt">Yangilangan:</span>
                    <span id="aqiUpdatedTime" class="font-mono text-white/90">--:--</span>
                </div>
            </div>

            <!-- Gauge and Big AQI Number -->
            <div class="flex items-center justify-between pt-3 pb-1">
                <div class="flex flex-col">
                    <div class="flex items-baseline gap-2">
                        <span id="aqiNumber" class="text-5xl font-black tracking-tight font-sans">--</span>
                        <span id="aqiLevelBadge" class="text-sm font-bold px-3 py-1 rounded-full uppercase tracking-wide bg-emerald-500/30 text-emerald-300 border border-emerald-400/30">
                            Yuklanmoqda
                        </span>
                    </div>
                </div>

                <!-- Circular Visual Barometer -->
                <div class="relative w-20 h-20 flex items-center justify-center">
                    <svg class="w-20 h-20 transform -rotate-90" viewBox="0 0 100 100">
                        <circle cx="50" cy="50" r="40" stroke="rgba(255,255,255,0.15)" stroke-width="8" fill="none" stroke-linecap="round"></circle>
                        <circle id="aqiProgressCircle" cx="50" cy="50" r="40" stroke="#22c55e" stroke-width="9" fill="none" stroke-linecap="round" stroke-dasharray="251.2" stroke-dashoffset="251.2" class="transition-all duration-1000 ease-out"></circle>
                    </svg>
                    <div class="absolute inset-0 flex flex-col items-center justify-center">
                        <div id="aqiGaugeCenterIcon" class="w-6 h-6 flex items-center justify-center"></div>
                        <span class="text-[8px] uppercase font-bold text-white/60 mt-0.5">AQI</span>
                    </div>
                </div>
            </div>

            <!-- Smart Recommendations (Kiyim, Tashqarida, Havo) -->
            <div id="smartAdviceList" class="mt-3 pt-3 border-t border-white/10 flex flex-col gap-2">
                <div class="flex items-center gap-2.5 text-xs text-white/90">
                    <span id="advIconClothing" class="w-6 h-6 rounded-lg bg-white/10 flex items-center justify-center flex-shrink-0 text-sm">🧥</span>
                    <span id="advTextClothing" class="leading-snug">Yuklanmoqda...</span>
                </div>
                <div class="flex items-center gap-2.5 text-xs text-white/90">
                    <span id="advIconOutdoors" class="w-6 h-6 rounded-lg bg-white/10 flex items-center justify-center flex-shrink-0 text-sm">🌤</span>
                    <span id="advTextOutdoors" class="leading-snug">Yuklanmoqda...</span>
                </div>
                <div class="flex items-center gap-2.5 text-xs text-white/90">
                    <span id="advIconHealth" class="w-6 h-6 rounded-lg bg-white/10 flex items-center justify-center flex-shrink-0 text-sm">🌿</span>
                    <span id="advTextHealth" class="leading-snug">Havo ma'lumotlari tahlil qilinmoqda...</span>
                </div>
            </div>

            <!-- Pollutant Breakdown (PM2.5 and PM10) -->
            <div class="grid grid-cols-2 gap-2.5 mt-3 pt-3 border-t border-white/10 text-xs">
                <div class="bg-black/15 rounded-xl p-2.5 flex items-center justify-between">
                    <div>
                        <div class="text-white/60 font-semibold">PM2.5</div>
                        <div id="valPm25" class="text-base font-bold text-white mt-0.5">-- <span class="text-[10px] text-white/60 font-normal">µg/m³</span></div>
                    </div>
                    <span class="text-[10px] font-semibold tracking-wider px-2 py-0.5 rounded bg-white/10 text-white/60 uppercase" id="badgePm25">EPA</span>
                </div>
                <div class="bg-black/15 rounded-xl p-2.5 flex items-center justify-between">
                    <div>
                        <div class="text-white/60 font-semibold">PM10</div>
                        <div id="valPm10" class="text-base font-bold text-white mt-0.5">-- <span class="text-[10px] text-white/60 font-normal">µg/m³</span></div>
                    </div>
                    <span class="text-[10px] font-semibold tracking-wider px-2 py-0.5 rounded bg-white/10 text-white/60 uppercase" id="badgePm10">EPA</span>
                </div>
            </div>
        </section>

        <!-- 24-Hour Forecast (Hourly) -->
        <section class="glass-card p-4">
            <div class="flex items-center gap-2 pb-3 mb-1 text-xs uppercase tracking-wider font-bold text-white/80 border-b border-white/10">
                <span class="w-4 h-4 text-sky-300 flex items-center justify-center flex-shrink-0">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
                </span>
                <span id="tHourlyTitle">24 Soatlik Prognoz</span>
            </div>
            <div id="hourlyContainer" class="flex items-center gap-3 overflow-x-auto hide-scrollbar pt-2 pb-1 scroll-smooth">
                <div class="flex gap-3">
                    <div class="w-16 h-24 bg-white/10 rounded-2xl animate-pulse"></div>
                    <div class="w-16 h-24 bg-white/10 rounded-2xl animate-pulse"></div>
                    <div class="w-16 h-24 bg-white/10 rounded-2xl animate-pulse"></div>
                    <div class="w-16 h-24 bg-white/10 rounded-2xl animate-pulse"></div>
                </div>
            </div>
        </section>

        <!-- 7-Day Weekly Forecast -->
        <section class="glass-card p-4">
            <div class="flex items-center gap-2 pb-3 mb-2 text-xs uppercase tracking-wider font-bold text-white/80 border-b border-white/10">
                <span class="w-4 h-4 text-sky-300 flex items-center justify-center flex-shrink-0">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><rect x="3" y="4" width="18" height="17" rx="3"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/><circle cx="8" cy="14" r="1" fill="currentColor"/><circle cx="12" cy="14" r="1" fill="currentColor"/><circle cx="16" cy="14" r="1" fill="currentColor"/></svg>
                </span>
                <span id="tWeeklyTitle">7 Kunlik Prognoz</span>
            </div>
            <div id="weeklyContainer" class="flex flex-col divide-y divide-white/10">
                <div class="py-2.5 flex justify-between animate-pulse"><div class="w-16 h-4 bg-white/10 rounded"></div><div class="w-32 h-4 bg-white/10 rounded"></div></div>
                <div class="py-2.5 flex justify-between animate-pulse"><div class="w-16 h-4 bg-white/10 rounded"></div><div class="w-32 h-4 bg-white/10 rounded"></div></div>
                <div class="py-2.5 flex justify-between animate-pulse"><div class="w-16 h-4 bg-white/10 rounded"></div><div class="w-32 h-4 bg-white/10 rounded"></div></div>
            </div>
        </section>

        <!-- Bento Grid Details (iOS Weather Widgets) -->
        <section class="grid grid-cols-2 gap-3">
            <!-- Wind -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-sky-300 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M4 8h10.5a2.5 2.5 0 1 0-2.5-2.5"/><path d="M2 13h15.5a3 3 0 1 0-3-3"/><path d="M7 18h7a2 2 0 1 0-2-2"/></svg>
                    </span>
                    <span id="tWindTitle">Shamol</span>
                </div>
                <div>
                    <div class="text-2xl font-bold font-sans"><span id="valWindSpeed">--</span> <span class="text-xs font-normal text-white/70">m/s</span></div>
                    <div id="valWindDir" class="text-xs text-white/80 mt-1 truncate">Shimoliy</div>
                </div>
                <div class="text-[11px] text-white/60 flex items-center justify-between">
                    <span id="lblCompass">Kompas:</span>
                    <span id="valWindCompass" class="font-mono text-white/90">--°</span>
                </div>
            </div>

            <!-- Humidity -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-cyan-300 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" class="w-full h-full"><path d="M12 2.5 C12 2.5 5 11 5 16 A 7 7 0 0 0 19 16 C19 11 12 2.5 12 2.5 Z" fill="#0284C7" stroke="#38BDF8" stroke-width="1.6"/><path d="M9 14.5 A 3.5 3.5 0 0 0 12 18" stroke="#FFFFFF" stroke-width="1.4" stroke-linecap="round" opacity="0.8"/></svg>
                    </span>
                    <span id="tHumidityTitle">Namlik</span>
                </div>
                <div>
                    <div class="text-2xl font-bold font-sans"><span id="valHumidity">--</span><span class="text-sm font-normal text-white/70">%</span></div>
                    <div id="valHumidityComfort" class="text-xs text-white/80 mt-1">Qulay darajada</div>
                </div>
                <div class="w-full bg-white/10 h-1.5 rounded-full overflow-hidden">
                    <div id="barHumidity" class="bg-sky-400 h-full rounded-full transition-all duration-700" style="width: 50%;"></div>
                </div>
            </div>

            <!-- UV Index -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-amber-300 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>
                    </span>
                    <span id="tUvTitle">UV Indeksi</span>
                </div>
                <div>
                    <div class="text-2xl font-bold font-sans" id="valUv">--</div>
                    <div id="valUvDesc" class="text-xs text-white/80 mt-1">O'rtacha xavf</div>
                </div>
                <div class="w-full bg-gradient-to-r from-green-400 via-yellow-400 to-violet-500 h-1.5 rounded-full"></div>
            </div>

            <!-- Sun (Sunrise & Sunset) -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-amber-400 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M3 18h18"/><path d="M7 18a5 5 0 0 1 10 0"/><path d="M12 7V4M17 9l2-2M7 9L5 7"/></svg>
                    </span>
                    <span id="tSunTitle">Quyosh</span>
                </div>
                <div class="flex justify-between items-center text-xs">
                    <div>
                        <div class="text-white/60 text-[10px]" id="lblSunrise">Chiqishi</div>
                        <div id="valSunrise" class="font-bold text-white mt-0.5">--:--</div>
                    </div>
                    <div class="text-right">
                        <div class="text-white/60 text-[10px]" id="lblSunset">Botishi</div>
                        <div id="valSunset" class="font-bold text-white mt-0.5">--:--</div>
                    </div>
                </div>
                <div class="relative w-full bg-white/10 h-1.5 rounded-full mt-1">
                    <div id="sunPosDot" class="absolute -top-1 w-3.5 h-3.5 bg-amber-300 rounded-full shadow-md transition-all duration-700" style="left: 50%;"></div>
                </div>
            </div>

            <!-- Pressure -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-violet-300 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 1.5"/><path d="M9 3h6"/></svg>
                    </span>
                    <span id="tPressureTitle">Bosim</span>
                </div>
                <div>
                    <div class="text-2xl font-bold font-sans"><span id="valPressureMmhg">--</span> <span class="text-xs font-normal text-white/70">mmHg</span></div>
                    <div id="valPressureHpa" class="text-xs text-white/80 mt-1">-- hPa</div>
                </div>
                <div class="text-[11px] text-white/60" id="lblPressureDesc">Normal atmosfera</div>
            </div>

            <!-- EkoRadar Status Card -->
            <div class="glass-card p-4 flex flex-col justify-between h-36">
                <div class="flex items-center gap-1.5 text-xs font-semibold text-white/70 uppercase">
                    <span class="w-4 h-4 text-emerald-400 flex items-center justify-center flex-shrink-0">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="9"/><path d="M12 3a14.5 14.5 0 0 1 0 18a14.5 14.5 0 0 1 0-18z"/></svg>
                    </span>
                    <span id="botTitle">EkoRadar</span>
                </div>
                <div>
                    <div class="text-sm font-bold" id="botSubtitle">AQI va Ob-havo</div>
                    <div class="text-[11px] text-white/70 mt-1" id="botDesc">Avtomatlashtirilgan monitoring tizimi</div>
                </div>
                <button onclick="closeMiniApp()" id="btnClose" class="w-full py-1.5 rounded-xl bg-white/20 active:scale-95 transition text-xs font-bold text-center">
                    Yopish ✕
                </button>
            </div>
        </section>

    </div>

    <!-- District Selector Drawer / Modal -->
    <div id="districtModal" class="fixed inset-0 z-50 bg-black/60 backdrop-blur-md hidden opacity-0 transition-opacity duration-300 flex items-end sm:items-center justify-center p-0 sm:p-4">
        <div id="districtModalCard" class="w-full max-w-md bg-slate-900 border border-white/20 rounded-t-3xl sm:rounded-3xl p-5 max-h-[85vh] flex flex-col transform translate-y-full transition-transform duration-300 shadow-2xl">
            <div class="flex items-center justify-between pb-3 border-b border-white/10">
                <div class="flex items-center gap-2">
                    <span class="w-5 h-5 text-sky-400 flex items-center justify-center">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M12 21c-4-4.5-7-8.5-7-12a7 7 0 0 1 14 0c0 3.5-3 7.5-7 12z"/><circle cx="12" cy="9" r="2.5" fill="currentColor"/></svg>
                    </span>
                    <h3 class="text-base font-bold" id="tChooseDistrictModal">Joylashuvlar</h3>
                </div>
                <button onclick="closeDistrictModal()" class="w-8 h-8 rounded-full bg-white/10 flex items-center justify-center text-white/70 active:scale-90 transition">✕</button>
            </div>

            <div class="pt-3 pb-2 flex flex-col gap-2">
                <div class="relative">
                    <input type="text" id="districtSearchInput" oninput="handleDistrictSearch(this.value)" placeholder="Shahar yoki tuman qidirish..." class="w-full bg-white/10 border border-white/15 rounded-xl px-4 py-2.5 text-sm text-white placeholder-white/40 focus:outline-none focus:border-sky-400 transition pr-9">
                    <div id="searchSpinner" class="absolute right-3 top-3 hidden">
                        <svg class="animate-spin h-4 w-4 text-sky-400" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" fill="none"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path></svg>
                    </div>
                </div>
                <button onclick="detectMyLocation()" id="btnDetectGps" class="w-full py-2 px-3 rounded-xl bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/35 text-xs font-bold text-sky-200 flex items-center justify-center gap-1.5 active:scale-98 transition">
                    <span class="w-3.5 h-3.5 flex items-center justify-center text-sky-300">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>
                    </span>
                    <span id="lblDetectGps">Joriy joylashuvimni aniqlash (GPS)</span>
                </button>
            </div>

            <div id="searchSectionHeader" class="hidden text-[11px] font-bold text-white/60 uppercase tracking-wider pb-1 pt-1 flex items-center justify-between">
                <span id="lblSearchResultsTitle">Qidiruv natijalari</span>
                <span id="lblGlobalSearchBadge" class="text-[10px] text-sky-400 font-normal">Global qidiruv</span>
            </div>

            <div id="districtListScroll" class="flex-1 overflow-y-auto hide-scrollbar flex flex-col gap-2 py-1"></div>
        </div>
    </div>

    <!-- Settings Modal / Drawer -->
    <div id="settingsModal" class="fixed inset-0 z-50 bg-black/60 backdrop-blur-md hidden opacity-0 transition-opacity duration-300 flex items-end sm:items-center justify-center p-0 sm:p-4">
        <div id="settingsModalCard" class="w-full max-w-md bg-slate-900 border border-white/20 rounded-t-3xl sm:rounded-3xl p-5 max-h-[88vh] flex flex-col transform translate-y-full transition-transform duration-300 shadow-2xl">
            <div class="flex items-center justify-between pb-3 border-b border-white/10">
                <div class="flex items-center gap-2">
                    <span class="w-5 h-5 text-sky-400 flex items-center justify-center">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
                    </span>
                    <h3 class="text-base font-bold" id="tSettingsModalTitle">Sozlamalar</h3>
                </div>
                <button onclick="closeSettingsModal()" class="w-8 h-8 rounded-full bg-white/10 flex items-center justify-center text-white/70 active:scale-90 transition">✕</button>
            </div>

            <div class="flex-1 overflow-y-auto hide-scrollbar flex flex-col gap-3 py-3">
                <div class="bg-white/5 border border-white/10 rounded-2xl p-3.5 flex flex-col gap-3">
                    <div class="text-xs uppercase tracking-wider font-bold text-white/70 flex items-center gap-1.5" id="tSectionAlerts">
                        <span class="w-4 h-4 text-sky-300 flex items-center justify-center">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
                        </span>
                        <span id="tSectionAlertsText">Bildirishnomalar</span>
                    </div>

                    <div class="flex items-center justify-between pt-1">
                        <div class="pr-3">
                            <div class="text-xs font-bold text-white/90 flex items-center gap-1.5">
                                <span class="w-3.5 h-3.5 text-amber-400 flex items-center justify-center flex-shrink-0">
                                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
                                </span>
                                <span id="lblSettingAlert">Xavfli havo xabarlari</span>
                            </div>
                            <div class="text-[10px] text-white/60 leading-tight mt-0.5" id="lblSettingAlertDesc">AQI zararli darajaga yetganda avtomatik ogohlantirish</div>
                        </div>
                        <label class="relative inline-flex items-center cursor-pointer flex-shrink-0">
                            <input type="checkbox" id="settingAlertToggle" onchange="onSettingToggle('alert')" class="sr-only peer">
                            <div class="w-10 h-5 bg-white/20 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-emerald-500"></div>
                        </label>
                    </div>

                    <div class="h-px bg-white/10 my-0.5"></div>

                    <div class="flex items-center justify-between">
                        <div class="pr-3">
                            <div class="text-xs font-bold text-white/90 flex items-center gap-1.5">
                                <span class="w-3.5 h-3.5 text-amber-300 flex items-center justify-center flex-shrink-0">
                                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>
                                </span>
                                <span id="lblSettingDigest">Ertalabki xabar</span>
                            </div>
                            <div class="text-[10px] text-white/60 leading-tight mt-0.5" id="lblSettingDigestDesc">Har tong kungi ob-havo va havo sifati ma'lumoti</div>
                        </div>
                        <label class="relative inline-flex items-center cursor-pointer flex-shrink-0">
                            <input type="checkbox" id="settingDigestToggle" onchange="onSettingToggle('digest')" class="sr-only peer">
                            <div class="w-10 h-5 bg-white/20 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-emerald-500"></div>
                        </label>
                    </div>
                </div>

                <div id="settingsScheduleSection" class="bg-white/5 border border-white/10 rounded-2xl p-3.5 flex flex-col gap-3 transition">
                    <div class="text-xs uppercase tracking-wider font-bold text-white/70 flex items-center gap-1.5" id="tSectionSchedule">
                        <span class="w-4 h-4 text-sky-300 flex items-center justify-center">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
                        </span>
                        <span id="tSectionScheduleText">Vaqt va mintaqa</span>
                    </div>

                    <div>
                        <div class="text-[11px] font-semibold text-white/80 mb-2" id="lblDigestTimeTitle">Xabar yuborish vaqti</div>
                        <div class="grid grid-cols-3 gap-1.5" id="digestTimePills">
                            <button onclick="setDigestTime('06:00')" data-time="06:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 transition">06:00</button>
                            <button onclick="setDigestTime('07:00')" data-time="07:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-sky-600 text-white transition">07:00</button>
                            <button onclick="setDigestTime('08:00')" data-time="08:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 transition">08:00</button>
                            <button onclick="setDigestTime('09:00')" data-time="09:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 transition">09:00</button>
                            <button onclick="setDigestTime('10:00')" data-time="10:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 transition">10:00</button>
                            <button onclick="setDigestTime('11:00')" data-time="11:00" class="time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 transition">11:00</button>
                        </div>
                    </div>

                    <div class="pt-0.5">
                        <div class="text-[11px] font-semibold text-white/80 mb-1.5" id="lblTimezoneTitle">Vaqt mintaqasi</div>
                        <select id="settingTimezoneSelect" onchange="onTimezoneChange(this.value)" class="w-full bg-slate-800 border border-white/20 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-sky-400 transition">
                            <option value="auto">🌐 Avtomatik (hudud bo'yicha)</option>
                            <option value="Asia/Tashkent">🇺🇿 Toshkent (UTC+5)</option>
                            <option value="Europe/Moscow">🇷🇺 Moskva (UTC+3)</option>
                            <option value="Asia/Tokyo">🇯🇵 Tokio (UTC+9)</option>
                            <option value="Asia/Dubai">🇦🇪 Dubay (UTC+4)</option>
                            <option value="Asia/Almaty">🇰🇿 Olmaota (UTC+5)</option>
                            <option value="Europe/Istanbul">🇹🇷 Istanbul (UTC+3)</option>
                            <option value="Europe/London">🇬🇧 London (UTC+0)</option>
                            <option value="America/New_York">🇺🇸 Nyu-York (UTC-5)</option>
                            <option value="UTC">⏱ UTC (UTC+0)</option>
                        </select>
                    </div>
                </div>

                <div class="bg-white/5 border border-white/10 rounded-2xl p-3.5 flex flex-col gap-2.5">
                    <div class="text-xs uppercase tracking-wider font-bold text-white/70 flex items-center gap-1.5" id="tSectionHome">
                        <span class="w-4 h-4 text-amber-300 flex items-center justify-center">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M3 10.5L12 3l9 7.5V20a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-9.5z"/><path d="M9 22V12h6v10"/></svg>
                        </span>
                        <span id="tSectionHomeText">Asosiy uy hududi</span>
                    </div>
                    <div class="text-[10px] text-white/60 leading-relaxed" id="lblHomeDesc">
                        Boshqa shahar yoki viloyatga borganingizda ham ertalabki xabarlar va ogohlantirishlar aynan uy hududingiz bo'yicha yuboriladi.
                    </div>
                    <div class="flex items-center justify-between p-2 rounded-xl bg-white/5 border border-white/10">
                        <span class="text-xs text-white/70" id="lblCurrentHomeLabel">Uy hududingiz:</span>
                        <span id="settingsHomeName" class="text-xs font-bold text-sky-300">Chilonzor</span>
                    </div>
                    <div class="flex gap-2 pt-0.5">
                        <button onclick="setHomeToCurrentDistrict()" class="flex-1 py-2 rounded-xl bg-sky-600/40 hover:bg-sky-600/60 border border-sky-400/40 text-xs font-bold text-white transition active:scale-95 flex items-center justify-center gap-1.5" id="btnSetCurrentAsHome">
                            <span class="w-3.5 h-3.5 text-rose-400 flex items-center justify-center flex-shrink-0">
                                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M12 21c-4-4.5-7-8.5-7-12a7 7 0 0 1 14 0c0 3.5-3 7.5-7 12z"/><circle cx="12" cy="9" r="2.5" fill="currentColor"/></svg>
                            </span>
                            <span id="btnSetCurrentAsHomeText">Joriy hududni uy qilish</span>
                        </button>
                        <button onclick="clearHomeDistrict()" class="px-3 py-2 rounded-xl bg-white/10 hover:bg-white/15 text-xs text-white/70 transition active:scale-95 flex items-center justify-center gap-1.5" id="btnClearHome">
                            <span class="w-3.5 h-3.5 text-rose-400 flex items-center justify-center flex-shrink-0">
                                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
                            </span>
                            <span id="btnClearHomeText">O'chirish</span>
                        </button>
                    </div>
                </div>

                <div id="settingsSaveToast" class="text-center text-xs text-emerald-400 font-semibold py-0.5 opacity-0 transition-opacity duration-200">
                    ✓ Sozlamalar saqlandi
                </div>
            </div>
        </div>
    </div>

    <script>
        const tg = window.Telegram?.WebApp;

        function tgSupports(minVersion) {
            if (!tg) return false;
            try {
                if (typeof tg.isVersionAtLeast === 'function') {
                    return tg.isVersionAtLeast(minVersion);
                }
                const cur = String(tg.version || '6.0').split('.').map(Number);
                const req = String(minVersion).split('.').map(Number);
                for (let i = 0; i < Math.max(cur.length, req.length); i++) {
                    const a = cur[i] || 0;
                    const b = req[i] || 0;
                    if (a !== b) return a > b;
                }
                return true;
            } catch(e) {
                return false;
            }
        }

        function setTgColors(headerColor, bgColor) {
            if (!tgSupports('6.1')) return;
            try {
                tg.setHeaderColor?.(headerColor);
                tg.setBackgroundColor?.(bgColor);
            } catch(e) {}
        }

        function applyTelegramSafeAreas() {
            if (!tg) return;
            const safeTop = tg.safeAreaInset?.top || 0;
            const contentTop = tg.contentSafeAreaInset?.top || 0;
            const safeBottom = tg.safeAreaInset?.bottom || 0;
            document.documentElement.style.setProperty('--tg-safe-top', `${safeTop + contentTop}px`);
            document.documentElement.style.setProperty('--tg-safe-bottom', `${safeBottom}px`);
        }

        if (tg) {
            tg.ready();
            tg.expand();
            if (tgSupports('7.7')) {
                try { tg.disableVerticalSwipes?.(); } catch(e) {}
            }
            setTgColors('#0284c7', '#0369a1');
            if (tgSupports('8.0')) {
                applyTelegramSafeAreas();
                try {
                    tg.onEvent?.('safeAreaChanged', applyTelegramSafeAreas);
                    tg.onEvent?.('contentSafeAreaChanged', applyTelegramSafeAreas);
                } catch(e) {}
            }
        }

        function escHtml(str) {
            return String(str ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function tgFetch(url, options = {}) {
            const headers = Object.assign({}, options.headers || {});
            if (tg?.initData) {
                headers['X-Telegram-Init-Data'] = tg.initData;
            }
            return fetch(url, Object.assign({}, options, { headers }));
        }

        function cloudGet(key) {
            return new Promise((resolve) => {
                let fallback = null;
                try { fallback = localStorage.getItem(key); } catch(e) {}
                if (tgSupports('6.9') && tg?.CloudStorage?.getItem) {
                    try {
                        tg.CloudStorage.getItem(key, (err, val) => {
                            if (!err && val) resolve(val);
                            else resolve(fallback);
                        });
                        return;
                    } catch(e) {}
                }
                resolve(fallback);
            });
        }

        function cloudSet(key, val) {
            try { localStorage.setItem(key, String(val)); } catch(e) {}
            if (tgSupports('6.9') && tg?.CloudStorage?.setItem) {
                try { tg.CloudStorage.setItem(key, String(val)); } catch(e) {}
            }
        }

        function detectInitialLang() {
            try {
                const stored = localStorage.getItem('ekoradar_lang');
                if (stored && ['uz', 'ru', 'en'].includes(stored)) return stored;
            } catch(e) {}
            const tgCode = (tg?.initDataUnsafe?.user?.language_code || '').toLowerCase();
            if (tgCode.startsWith('ru')) return 'ru';
            if (tgCode.startsWith('en')) return 'en';
            return 'uz';
        }

        const startParam =
            tg?.initDataUnsafe?.start_param ||
            new URLSearchParams(window.location.search).get('tgWebAppStartParam') ||
            '';

        let currentLang = detectInitialLang();
        let currentDistrictId = startParam ? null : (localStorage.getItem('havo_current_district_id') || null);
        let allDistricts = { city: [], regions: [], other: [] };
        let currentTab = 'city';
        let activeModal = null;

        function syncTelegramBackButton() {
            if (!tgSupports('6.1') || !tg?.BackButton) return;
            try {
                if (activeModal) {
                    tg.BackButton.show();
                } else {
                    tg.BackButton.hide();
                }
            } catch(e) {}
        }

        if (tgSupports('6.1') && tg?.BackButton) {
            try {
                tg.BackButton.onClick(() => {
                    if (activeModal === 'district') closeDistrictModal();
                    else if (activeModal === 'settings') closeSettingsModal();
                });
            } catch(e) {}
        }

        const AppIcons = {
            pin: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M12 21c-4-4.5-7-8.5-7-12a7 7 0 0 1 14 0c0 3.5-3 7.5-7 12z"/><circle cx="12" cy="9" r="2.5" fill="currentColor"/></svg>`,
            home: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><path d="M3 10.5L12 3l9 7.5V20a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-9.5z"/><path d="M9 22V12h6v10"/></svg>`,
            globe: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14.5 14.5 0 0 1 0 18a14.5 14.5 0 0 1 0-18z"/></svg>`,
            plus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" class="w-full h-full"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
            dropSmall: `<svg viewBox="0 0 16 16" fill="currentColor" class="w-2.5 h-2.5 inline-block"><path d="M8 2 C8 2 3.5 7.5 3.5 11 A 4.5 4.5 0 0 0 12.5 11 C12.5 7.5 8 2 8 2 Z"/></svg>`,
        };

        const WeatherIcons = {
            clearDay: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <radialGradient id="cd_sun" cx="35%" cy="35%" r="65%">
                            <stop offset="0%" stop-color="#FFF7B2"/>
                            <stop offset="35%" stop-color="#FBBF24"/>
                            <stop offset="80%" stop-color="#F59E0B"/>
                            <stop offset="100%" stop-color="#D97706"/>
                        </radialGradient>
                        <radialGradient id="cd_corona" cx="50%" cy="50%" r="50%">
                            <stop offset="45%" stop-color="#F59E0B" stop-opacity="0.35"/>
                            <stop offset="100%" stop-color="#F59E0B" stop-opacity="0"/>
                        </radialGradient>
                    </defs>
                    <circle cx="32" cy="32" r="28" fill="url(#cd_corona)"/>
                    <g stroke="#F59E0B" stroke-width="3" stroke-linecap="round" opacity="0.9">
                        <line x1="32" y1="8" x2="32" y2="3"/>
                        <line x1="32" y1="61" x2="32" y2="56"/>
                        <line x1="8" y1="32" x2="3" y2="32"/>
                        <line x1="61" y1="32" x2="56" y2="32"/>
                        <line x1="15" y1="15" x2="11" y2="11"/>
                        <line x1="53" y1="53" x2="49" y2="49"/>
                        <line x1="15" y1="49" x2="11" y2="53"/>
                        <line x1="53" y1="11" x2="49" y2="15"/>
                    </g>
                    <circle cx="32" cy="32" r="18" fill="url(#cd_sun)"/>
                    <path d="M23 21 A 12 12 0 0 1 38 20" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" opacity="0.65"/>
                </svg>`,

            clearNight: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="cn_moon" x1="15%" y1="10%" x2="85%" y2="90%">
                            <stop offset="0%" stop-color="#FEF9C3"/>
                            <stop offset="35%" stop-color="#FDE047"/>
                            <stop offset="70%" stop-color="#EAB308"/>
                            <stop offset="100%" stop-color="#CA8A04"/>
                        </linearGradient>
                        <linearGradient id="cn_crescent_bevel" x1="10%" y1="10%" x2="90%" y2="90%">
                            <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.95"/>
                            <stop offset="50%" stop-color="#FEF08A" stop-opacity="0.4"/>
                            <stop offset="100%" stop-color="#CA8A04" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <g fill="#FEF08A">
                        <path d="M15 16 L16.5 19.5 L20 21 L16.5 22.5 L15 26 L13.5 22.5 L10 21 L13.5 19.5 Z" opacity="0.95"/>
                        <path d="M48 13 L49.2 15.5 L52 16.5 L49.2 17.5 L48 20 L46.8 17.5 L44 16.5 L46.8 15.5 Z" opacity="0.8"/>
                        <circle cx="16" cy="45" r="1.5" opacity="0.75"/>
                        <circle cx="51" cy="36" r="1.3" opacity="0.7"/>
                        <circle cx="22" cy="54" r="1" opacity="0.6"/>
                    </g>
                    <path d="M40 10 C24 11 13 24 13 40 C13 51.5 21 59 31 60 C22.5 54 20.5 41 25.5 29 C29.5 20 36 14 45 11 C43.3 10.3 41.7 10 40 10 Z" fill="url(#cn_moon)"/>
                    <path d="M39 12 C25 13 15 25 15 40 C15 49.5 21 56 29 58" stroke="url(#cn_crescent_bevel)" stroke-width="2.5" stroke-linecap="round" fill="none"/>
                </svg>`,

            partlyCloudyDay: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <radialGradient id="pcd_sun" cx="35%" cy="35%" r="65%">
                            <stop offset="0%" stop-color="#FFF7B2"/>
                            <stop offset="40%" stop-color="#FBBF24"/>
                            <stop offset="85%" stop-color="#F59E0B"/>
                            <stop offset="100%" stop-color="#D97706"/>
                        </radialGradient>
                        <linearGradient id="pcd_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#FFFFFF"/>
                            <stop offset="65%" stop-color="#F1F5F9"/>
                            <stop offset="100%" stop-color="#CBD5E1"/>
                        </linearGradient>
                        <linearGradient id="pcd_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.22"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <circle cx="42" cy="24" r="13" fill="url(#pcd_sun)"/>
                    <g stroke="#F59E0B" stroke-width="2.2" stroke-linecap="round" opacity="0.85">
                        <line x1="42" y1="7" x2="42" y2="4"/>
                        <line x1="57" y1="17" x2="60" y2="15"/>
                        <line x1="59" y1="30" x2="62" y2="31"/>
                        <line x1="54" y1="9" x2="56" y2="7"/>
                    </g>
                    <ellipse cx="34" cy="50" rx="19" ry="3" fill="url(#pcd_shadow)"/>
                    <path d="M22 49 C15 49 10 44 10 38 C10 32.5 14 28 19.5 27.5 C21.5 20 28 15 35.5 15 C43.5 15 50 20.5 51.5 28 C56 29 59 33 59 38 C59 44 54 49 48 49 Z" fill="url(#pcd_cloud)"/>
                    <path d="M28 21 C32 18 39 18 43 22" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" opacity="0.8"/>
                    <path d="M14 35 C14 31 17 29 20 29" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" opacity="0.6"/>
                </svg>`,

            partlyCloudyNight: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="pcn_moon" x1="15%" y1="10%" x2="85%" y2="90%">
                            <stop offset="0%" stop-color="#FEF9C3"/>
                            <stop offset="35%" stop-color="#FDE047"/>
                            <stop offset="70%" stop-color="#EAB308"/>
                            <stop offset="100%" stop-color="#CA8A04"/>
                        </linearGradient>
                        <linearGradient id="pcn_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#FFFFFF"/>
                            <stop offset="65%" stop-color="#E2E8F0"/>
                            <stop offset="100%" stop-color="#94A3B8"/>
                        </linearGradient>
                        <linearGradient id="pcn_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.25"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <path d="M43 10 C34 11 27 18 27 27 C27 32 29 36 33 39 C29.5 35 28.5 28 32 21 C34.5 16 38.5 12 45 11 C44.3 10.6 43.6 10.2 43 10 Z" fill="url(#pcn_moon)"/>
                    <circle cx="50" cy="18" r="1.5" fill="#FEF08A" opacity="0.85"/>
                    <ellipse cx="34" cy="50" rx="19" ry="3" fill="url(#pcn_shadow)"/>
                    <path d="M22 49 C15 49 10 44 10 38 C10 32.5 14 28 19.5 27.5 C21.5 20 28 15 35.5 15 C43.5 15 50 20.5 51.5 28 C56 29 59 33 59 38 C59 44 54 49 48 49 Z" fill="url(#pcn_cloud)"/>
                    <path d="M28 21 C32 18 39 18 43 22" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" opacity="0.75"/>
                </svg>`,

            cloudy: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="c_back" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#CBD5E1"/>
                            <stop offset="100%" stop-color="#64748B"/>
                        </linearGradient>
                        <linearGradient id="c_front" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#FFFFFF"/>
                            <stop offset="65%" stop-color="#F1F5F9"/>
                            <stop offset="100%" stop-color="#CBD5E1"/>
                        </linearGradient>
                        <linearGradient id="c_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.22"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <path d="M30 40 C25 40 21 36 21 32 C21 27.5 24 24 28.5 23.5 C30 18 35 14 41 14 C47.5 14 53 18.5 54 24.5 C58 25.5 60 28.5 60 32.5 C60 37 56 40 51 40 Z" fill="url(#c_back)" opacity="0.9"/>
                    <ellipse cx="32" cy="51" rx="21" ry="3.5" fill="url(#c_shadow)"/>
                    <path d="M18 50 C12 50 8 45.5 8 40 C8 35 12 31 16.5 30.5 C18.5 23.5 24.5 19 31.5 19 C39 19 45 24 46.5 30.5 C50.5 31.5 53 35 53 39.5 C53 45 48.5 50 43 50 Z" fill="url(#c_front)"/>
                    <path d="M25 24 C28 22 34 22 38 25" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" opacity="0.75"/>
                </svg>`,

            rainLight: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="rl_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#FFFFFF"/>
                            <stop offset="65%" stop-color="#F1F5F9"/>
                            <stop offset="100%" stop-color="#CBD5E1"/>
                        </linearGradient>
                        <linearGradient id="rl_drop" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#38BDF8"/>
                            <stop offset="100%" stop-color="#0284C7"/>
                        </linearGradient>
                        <linearGradient id="rl_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.2"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <ellipse cx="32" cy="42" rx="20" ry="3" fill="url(#rl_shadow)"/>
                    <path d="M20 41 C14 41 10 37 10 32 C10 27.5 13.5 24 18 23.5 C20 17 26 13 32.5 13 C39.5 13 45 17.5 46.5 23.5 C50.5 24.5 53 27.5 53 32 C53 37 49 41 43.5 41 Z" fill="url(#rl_cloud)"/>
                    <path d="M26 18 C29 16 35 16 38 19" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" opacity="0.75"/>
                    <path d="M20 47 C20 45 22 43 22 43 C22 43 24 45 24 47 C24 48.5 23 50 22 50 C21 50 20 48.5 20 47 Z" fill="url(#rl_drop)"/>
                    <path d="M31 50 C31 48 33 46 33 46 C33 46 35 48 35 50 C35 51.5 34 53 33 53 C32 53 31 51.5 31 50 Z" fill="url(#rl_drop)"/>
                    <path d="M42 46 C42 44 44 42 44 42 C44 42 46 44 46 46 C46 47.5 45 49 44 49 C43 49 42 47.5 42 46 Z" fill="url(#rl_drop)"/>
                </svg>`,

            rainHeavy: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="rh_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#64748B"/>
                            <stop offset="60%" stop-color="#334155"/>
                            <stop offset="100%" stop-color="#1E293B"/>
                        </linearGradient>
                        <linearGradient id="rh_streak" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#38BDF8"/>
                            <stop offset="100%" stop-color="#0284C7"/>
                        </linearGradient>
                        <linearGradient id="rh_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.25"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <ellipse cx="32" cy="38" rx="20" ry="3" fill="url(#rh_shadow)"/>
                    <path d="M20 37 C14 37 10 33 10 28 C10 23.5 13.5 20 18 19.5 C20 13 26 9 32.5 9 C39.5 9 45 13.5 46.5 19.5 C50.5 20.5 53 23.5 53 28 C53 33 49 37 43.5 37 Z" fill="url(#rh_cloud)"/>
                    <path d="M26 14 C29 12 35 12 38 15" stroke="#CBD5E1" stroke-width="1.8" stroke-linecap="round" opacity="0.6"/>
                    <g stroke="url(#rh_streak)" stroke-width="2.5" stroke-linecap="round">
                        <line x1="18" y1="44" x2="14" y2="54"/>
                        <line x1="26" y1="44" x2="22" y2="56"/>
                        <line x1="34" y1="44" x2="30" y2="56"/>
                        <line x1="42" y1="44" x2="38" y2="56"/>
                        <line x1="49" y1="44" x2="46" y2="52"/>
                    </g>
                </svg>`,

            thunderstorm: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="ts_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#64748B"/>
                            <stop offset="60%" stop-color="#334155"/>
                            <stop offset="100%" stop-color="#1E293B"/>
                        </linearGradient>
                        <linearGradient id="ts_bolt" x1="0%" y1="0%" x2="100%" y2="100%">
                            <stop offset="0%" stop-color="#FEF08A"/>
                            <stop offset="50%" stop-color="#FACC15"/>
                            <stop offset="100%" stop-color="#EAB308"/>
                        </linearGradient>
                        <linearGradient id="ts_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.3"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <ellipse cx="32" cy="36" rx="20" ry="3" fill="url(#ts_shadow)"/>
                    <path d="M20 35 C14 35 10 31 10 26 C10 21.5 13.5 18 18 17.5 C20 11 26 7 32.5 7 C39.5 7 45 11.5 46.5 17.5 C50.5 18.5 53 21.5 53 26 C53 31 49 35 43.5 35 Z" fill="url(#ts_cloud)"/>
                    <path d="M26 12 C29 10 35 10 38 13" stroke="#94A3B8" stroke-width="1.8" stroke-linecap="round" opacity="0.6"/>
                    <polygon points="34,25 23,39 30,39 26,56 41,36 33,36 38,25" fill="url(#ts_bolt)"/>
                    <line x1="15" y1="44" x2="12" y2="52" stroke="#38BDF8" stroke-width="2" stroke-linecap="round"/>
                    <line x1="48" y1="43" x2="45" y2="51" stroke="#38BDF8" stroke-width="2" stroke-linecap="round"/>
                </svg>`,

            snow: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="sn_cloud" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#FFFFFF"/>
                            <stop offset="65%" stop-color="#F1F5F9"/>
                            <stop offset="100%" stop-color="#CBD5E1"/>
                        </linearGradient>
                        <linearGradient id="sn_shadow" x1="0%" y1="0%" x2="0%" y2="100%">
                            <stop offset="0%" stop-color="#0F172A" stop-opacity="0.22"/>
                            <stop offset="100%" stop-color="#0F172A" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <ellipse cx="32" cy="38" rx="20" ry="3" fill="url(#sn_shadow)"/>
                    <path d="M20 37 C14 37 10 33 10 28 C10 23.5 13.5 20 18 19.5 C20 13 26 9 32.5 9 C39.5 9 45 13.5 46.5 19.5 C50.5 20.5 53 23.5 53 28 C53 33 49 37 43.5 37 Z" fill="url(#sn_cloud)"/>
                    <path d="M26 14 C29 12 35 12 38 15" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" opacity="0.8"/>
                    <g stroke="#BAE6FD" stroke-width="2" stroke-linecap="round">
                        <g transform="translate(32, 48)">
                            <line x1="0" y1="-5" x2="0" y2="5"/>
                            <line x1="-5" y1="0" x2="5" y2="0"/>
                            <line x1="-3.5" y1="-3.5" x2="3.5" y2="3.5"/>
                            <line x1="-3.5" y1="3.5" x2="3.5" y2="-3.5"/>
                            <circle cx="0" cy="0" r="1" fill="#FFFFFF"/>
                        </g>
                        <g transform="translate(20, 46)">
                            <line x1="0" y1="-3.5" x2="0" y2="3.5"/>
                            <line x1="-3.5" y1="0" x2="3.5" y2="0"/>
                            <line x1="-2.5" y1="-2.5" x2="2.5" y2="2.5"/>
                            <line x1="-2.5" y1="2.5" x2="2.5" y2="-2.5"/>
                        </g>
                        <g transform="translate(44, 46)">
                            <line x1="0" y1="-3.5" x2="0" y2="3.5"/>
                            <line x1="-3.5" y1="0" x2="3.5" y2="0"/>
                            <line x1="-2.5" y1="-2.5" x2="2.5" y2="2.5"/>
                            <line x1="-2.5" y1="2.5" x2="2.5" y2="-2.5"/>
                        </g>
                    </g>
                </svg>`,

            fog: (cls) => `
                <svg viewBox="0 0 64 64" fill="none" class="${cls}">
                    <defs>
                        <linearGradient id="fog_g1" x1="0%" y1="0%" x2="100%" y2="0%">
                            <stop offset="0%" stop-color="#94A3B8" stop-opacity="0.2"/>
                            <stop offset="35%" stop-color="#E2E8F0" stop-opacity="0.95"/>
                            <stop offset="70%" stop-color="#CBD5E1" stop-opacity="0.9"/>
                            <stop offset="100%" stop-color="#94A3B8" stop-opacity="0.2"/>
                        </linearGradient>
                        <linearGradient id="fog_g2" x1="0%" y1="0%" x2="100%" y2="0%">
                            <stop offset="0%" stop-color="#94A3B8" stop-opacity="0.1"/>
                            <stop offset="40%" stop-color="#FFFFFF" stop-opacity="0.95"/>
                            <stop offset="75%" stop-color="#E2E8F0" stop-opacity="0.85"/>
                            <stop offset="100%" stop-color="#94A3B8" stop-opacity="0.1"/>
                        </linearGradient>
                    </defs>
                    <path d="M12 20 C18 16 26 24 34 20 C42 16 50 22 54 20" stroke="url(#fog_g1)" stroke-width="4" stroke-linecap="round"/>
                    <path d="M8 29 C16 25 24 33 32 29 C40 25 48 31 56 29" stroke="url(#fog_g2)" stroke-width="4.5" stroke-linecap="round"/>
                    <path d="M14 38 C20 34 28 42 36 38 C44 34 52 40 54 38" stroke="url(#fog_g1)" stroke-width="4" stroke-linecap="round"/>
                    <path d="M10 47 C17 43 25 51 33 47 C41 43 49 49 55 47" stroke="url(#fog_g2)" stroke-width="4" stroke-linecap="round"/>
                </svg>`,

            getAqiCenterLeaf: (color) => `
                <svg viewBox="0 0 24 24" fill="none" class="w-full h-full">
                    <path d="M4 20 C6 14 11 9 19 5 C19 13 14 18 8 20 Z" fill="${color}" fill-opacity="0.9" stroke="#FFFFFF" stroke-width="1.3"/>
                    <path d="M7 17 C10 13 13 10 17 7" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round" opacity="0.85"/>
                </svg>`,

            get: function(code, isNight = false, cls = "w-full h-full") {
                const c = Number(code) || 0;
                if (c === 0) return isNight ? this.clearNight(cls) : this.clearDay(cls);
                if (c === 1 || c === 2) return isNight ? this.partlyCloudyNight(cls) : this.partlyCloudyDay(cls);
                if (c === 3) return this.cloudy(cls);
                if (c === 45 || c === 48) return this.fog(cls);
                if ([51, 53, 55, 61, 80].includes(c)) return this.rainLight(cls);
                if ([63, 65, 81, 82].includes(c)) return this.rainHeavy(cls);
                if ([71, 73, 75, 77, 85, 86].includes(c)) return this.snow(cls);
                if ([95, 96, 99].includes(c)) return this.thunderstorm(cls);
                return isNight ? this.partlyCloudyNight(cls) : this.partlyCloudyDay(cls);
            }
        };

        const I18N = {
            uz: {
                aqiTitle: "Havo Sifati (AQI)",
                hourlyTitle: "24 Soatlik Prognoz",
                weeklyTitle: "7 Kunlik Prognoz",
                windTitle: "Shamol",
                humidityTitle: "Namlik",
                uvTitle: "UV Indeksi",
                sunTitle: "Quyosh",
                pressureTitle: "Bosim",
                chooseModal: "Joylashuvlar",
                searchPlaceholder: "Shahar yoki tuman qidirish...",
                myHomeTitle: "Mening Uyim",
                homeSubtitle: "Asosiy uy hududi",
                noHomeSet: "Uy belgilanmagan",
                setHomeHint: "Qidiruvdan tanlang",
                savedLocationsTitle: "Saqlangan joylashuvlar",
                noSavedLocations: "Hali saqlangan joylar yo'q",
                setAsHome: "Uy",
                saveLocation: "Saqlash",
                activeBadge: "Faol",
                globalResultsTitle: "Dunyo bo'ylab topilgan hududlar",
                globalSearchBadge: "Global qidiruv",
                max: "Maks",
                min: "Min",
                feelsLike: "Tuyulishi",
                compass: "Kompas:",
                sunrise: "Chiqishi",
                sunset: "Botishi",
                pressureNormal: "Normal atmosfera",
                humidityComfortGood: "Qulay darajada",
                humidityComfortDry: "Quruq havo",
                humidityComfortHumid: "Yuqori namlik",
                botTitle: "EkoRadar",
                botSubtitle: "AQI va Ob-havo",
                botDesc: "Avtomatlashtirilgan monitoring tizimi",
                lblLoadingIndicator: "Yangilanmoqda...",
                close: "Yopish ✕",
                now: "Hozir",
                today: "Bugun",
                tomorrow: "Ertaga",
                notFound: "Hudud topilmadi",
                select: "Tanlash →",
                updatedAt: "Yangilangan:",
                epaBadge: "EPA",
                loading: "Yuklanmoqda...",
                analyzingAir: "Havo ma'lumotlari tahlil qilinmoqda...",
                settingsTitle: "Sozlamalar va Bildirishnomalar",
                secAlerts: "Bildirishnomalar",
                lblAlert: "Xavfli havo xabarlari",
                lblAlertDesc: "AQI zararli darajaga yetganda avtomatik ogohlantirish",
                lblDigest: "Ertalabki xabar",
                lblDigestDesc: "Har tong kungi ob-havo va havo sifati ma'lumoti",
                secSchedule: "Vaqt va mintaqa",
                lblDigestTime: "Xabar yuborish vaqti",
                lblTimezone: "Vaqt mintaqasi",
                secHome: "Asosiy uy hududi",
                lblHomeDesc: "Boshqa shahar yoki viloyatga borganingizda ham ertalabki xabarlar va ogohlantirishlar aynan uy hududingiz bo'yicha yuboriladi.",
                lblYourHome: "Uy hududingiz:",
                btnSetHome: "Joriy hududni uy qilish",
                btnClearHome: "O'chirish",
                savedToast: "✓ Sozlamalar saqlandi",
                detectGps: "Joriy joylashuvimni aniqlash (GPS)",
                detectingGps: "Joylashuv aniqlanmoqda...",
                gpsUnavailable: "GPS lokatsiyani olish imkoni bo'lmadi",
                tabCity: "Toshkent tumanlari",
                tabRegions: "Viloyatlar",
                errorLoad: "Ma'lumotlarni yuklashda xatolik yuz berdi",
                retryBtn: "Qayta urinish",
            },
            ru: {
                aqiTitle: "Качество Воздуха (AQI)",
                hourlyTitle: "Прогноз на 24 Часа",
                weeklyTitle: "Прогноз на 7 Дней",
                windTitle: "Ветер",
                humidityTitle: "Влажность",
                uvTitle: "УФ-Индекс",
                sunTitle: "Солнце",
                pressureTitle: "Давление",
                chooseModal: "Места и города",
                searchPlaceholder: "Поиск города или района...",
                myHomeTitle: "Мой дом",
                homeSubtitle: "Основной домашний регион",
                noHomeSet: "Дом не указан",
                setHomeHint: "Выберите дом через поиск",
                savedLocationsTitle: "Сохраненные места",
                noSavedLocations: "Нет сохраненных мест",
                setAsHome: "Дом",
                saveLocation: "Сохранить",
                activeBadge: "Активно",
                globalResultsTitle: "Результаты глобального поиска",
                globalSearchBadge: "Глобальный поиск",
                max: "Макс",
                min: "Мин",
                feelsLike: "Ощущается",
                compass: "Компас:",
                sunrise: "Восход",
                sunset: "Закат",
                pressureNormal: "Нормальное давление",
                humidityComfortGood: "Комфортная влажность",
                humidityComfortDry: "Сухой воздух",
                humidityComfortHumid: "Высокая влажность",
                botTitle: "EkoRadar",
                botSubtitle: "AQI и Погода",
                botDesc: "Автоматизированный мониторинг",
                lblLoadingIndicator: "Обновление...",
                close: "Закрыть ✕",
                now: "Сейчас",
                today: "Сегодня",
                tomorrow: "Завтра",
                notFound: "Район не найден",
                select: "Выбрать →",
                updatedAt: "Обновлено:",
                epaBadge: "EPA",
                loading: "Загрузка...",
                analyzingAir: "Анализ качества воздуха...",
                settingsTitle: "Настройки и уведомления",
                secAlerts: "Уведомления",
                lblAlert: "Опасный воздух",
                lblAlertDesc: "Автоматическое оповещение при опасном AQI",
                lblDigest: "Утренний дайджест",
                lblDigestDesc: "Ежедневная утренняя сводка погоды и воздуха",
                secSchedule: "Время и часовой пояс",
                lblDigestTime: "Время отправки",
                lblTimezone: "Часовой пояс",
                secHome: "Домашний регион",
                lblHomeDesc: "Даже во время поездок уведомления и сводки будут приходить по вашему домашнему району.",
                lblYourHome: "Ваш дом:",
                btnSetHome: "Сделать текущий домашним",
                btnClearHome: "Удалить",
                savedToast: "✓ Настройки сохранены",
                detectGps: "Определить мое местоположение (GPS)",
                detectingGps: "Определение геопозиции...",
                gpsUnavailable: "Не удалось получить геолокацию",
                tabCity: "Районы Ташкента",
                tabRegions: "Регионы",
                errorLoad: "Ошибка при загрузке данных",
                retryBtn: "Повторить",
            },
            en: {
                aqiTitle: "Air Quality (AQI)",
                hourlyTitle: "24-Hour Forecast",
                weeklyTitle: "7-Day Forecast",
                windTitle: "Wind",
                humidityTitle: "Humidity",
                uvTitle: "UV Index",
                sunTitle: "Sun Position",
                pressureTitle: "Pressure",
                chooseModal: "Locations",
                searchPlaceholder: "Search city or district...",
                myHomeTitle: "My Home",
                homeSubtitle: "Primary home district",
                noHomeSet: "No home set",
                setHomeHint: "Select via search above",
                savedLocationsTitle: "Saved Locations",
                noSavedLocations: "No saved locations yet",
                setAsHome: "Home",
                saveLocation: "Save",
                activeBadge: "Active",
                globalResultsTitle: "Global Search Results",
                globalSearchBadge: "Global search",
                max: "High",
                min: "Low",
                feelsLike: "Feels like",
                compass: "Compass:",
                sunrise: "Sunrise",
                sunset: "Sunset",
                pressureNormal: "Standard pressure",
                humidityComfortGood: "Comfortable",
                humidityComfortDry: "Dry air",
                humidityComfortHumid: "High humidity",
                botTitle: "EkoRadar",
                botSubtitle: "AQI & Weather",
                botDesc: "Automated monitoring system",
                lblLoadingIndicator: "Updating...",
                close: "Close ✕",
                now: "Now",
                today: "Today",
                tomorrow: "Tomorrow",
                notFound: "District not found",
                select: "Select →",
                updatedAt: "Updated:",
                epaBadge: "EPA",
                loading: "Loading...",
                analyzingAir: "Analyzing air quality...",
                settingsTitle: "Settings & Notifications",
                secAlerts: "Notifications",
                lblAlert: "Hazardous Air Alerts",
                lblAlertDesc: "Automatic alert when AQI reaches unhealthy levels",
                lblDigest: "Daily Morning Digest",
                lblDigestDesc: "Daily morning forecast and air quality summary",
                secSchedule: "Schedule & Timezone",
                lblDigestTime: "Digest Delivery Time",
                lblTimezone: "Timezone",
                secHome: "Home District",
                lblHomeDesc: "Morning digests and hazardous air alerts are always delivered for your home district, even when traveling.",
                lblYourHome: "Home district:",
                btnSetHome: "Set current as Home",
                btnClearHome: "Clear",
                savedToast: "✓ Settings saved",
                detectGps: "Detect my location (GPS)",
                detectingGps: "Detecting location...",
                gpsUnavailable: "Could not access GPS location",
                tabCity: "Tashkent Districts",
                tabRegions: "Regions",
                errorLoad: "Failed to load weather data",
                retryBtn: "Retry",
            }
        };

        function haptic(type = 'light') {
            try {
                if (tgSupports('6.1') && tg?.HapticFeedback) {
                    tg.HapticFeedback.impactOccurred(type);
                }
            } catch(e) {}
        }

        function setText(id, text) {
            const el = document.getElementById(id);
            if (el && text !== undefined && text !== null) el.textContent = text;
        }

        function updateStaticTexts() {
            const t = I18N[currentLang] || I18N.uz;
            setText('tAqiTitle', t.aqiTitle);
            setText('tHourlyTitle', t.hourlyTitle);
            setText('tWeeklyTitle', t.weeklyTitle);
            setText('tWindTitle', t.windTitle);
            setText('tHumidityTitle', t.humidityTitle);
            setText('tUvTitle', t.uvTitle);
            setText('tSunTitle', t.sunTitle);
            setText('tPressureTitle', t.pressureTitle);
            setText('tChooseDistrictModal', t.chooseModal);

            const searchInput = document.getElementById('districtSearchInput');
            if (searchInput && t.searchPlaceholder) searchInput.placeholder = t.searchPlaceholder;

            setText('lblUpdatedAt', t.updatedAt);
            setText('lblCompass', t.compass);
            setText('lblSunrise', t.sunrise);
            setText('lblSunset', t.sunset);
            setText('lblPressureDesc', t.pressureNormal);
            setText('botTitle', t.botTitle);
            setText('botSubtitle', t.botSubtitle);
            setText('botDesc', t.botDesc);
            setText('lblLoadingIndicatorText', t.lblLoadingIndicator);
            setText('btnClose', t.close);
            setText('badgePm25', t.epaBadge);
            setText('badgePm10', t.epaBadge);

            const weatherCondEl = document.getElementById('weatherCondition');
            if (weatherCondEl && (weatherCondEl.textContent.includes('...') || ['Yuklanmoqda...', 'Загрузка...', 'Loading...'].includes(weatherCondEl.textContent))) {
                weatherCondEl.textContent = t.loading;
            }
            const aqiAdviceEl = document.getElementById('advTextHealth');
            if (aqiAdviceEl && (aqiAdviceEl.textContent.includes('...') || aqiAdviceEl.textContent.includes('tahlil') || aqiAdviceEl.textContent.includes('Анализ') || aqiAdviceEl.textContent.includes('Analyzing'))) {
                aqiAdviceEl.textContent = t.analyzingAir;
            }
            const tempRangeEl = document.getElementById('tempRange');
            if (tempRangeEl && tempRangeEl.textContent.includes('--')) {
                tempRangeEl.textContent = `${t.max}: --° • ${t.min}: --°`;
            }
            const feelsLikeEl = document.getElementById('feelsLike');
            if (feelsLikeEl && feelsLikeEl.textContent.includes('--')) {
                feelsLikeEl.textContent = `${t.feelsLike}: --°`;
            }

            const labels = { uz: 'UZ', ru: 'RU', en: 'EN' };
            setText('currentLangLabel', labels[currentLang] || 'UZ');

            ['uz', 'ru', 'en'].forEach(l => {
                const checkEl = document.getElementById('check' + l.charAt(0).toUpperCase() + l.slice(1));
                if (checkEl) {
                    if (l === currentLang) checkEl.classList.remove('hidden');
                    else checkEl.classList.add('hidden');
                }
            });

            setText('tSettingsModalTitle', t.settingsTitle);
            setText('tSectionAlertsText', t.secAlerts);
            setText('lblSettingAlert', t.lblAlert);
            setText('lblSettingAlertDesc', t.lblAlertDesc);
            setText('lblSettingDigest', t.lblDigest);
            setText('lblSettingDigestDesc', t.lblDigestDesc);
            setText('tSectionScheduleText', t.secSchedule);
            setText('lblDigestTimeTitle', t.lblDigestTime);
            setText('lblTimezoneTitle', t.lblTimezone);
            setText('tSectionHomeText', t.secHome);
            setText('lblHomeDesc', t.lblHomeDesc);
            setText('lblCurrentHomeLabel', t.lblYourHome);
            setText('btnSetCurrentAsHomeText', t.btnSetHome);
            setText('btnClearHomeText', t.btnClearHome);
            setText('settingsSaveToast', t.savedToast);
            setText('lblGlobalSearchBadge', t.globalSearchBadge);
            setText('lblSearchResultsTitle', t.globalResultsTitle);
            setText('lblDetectGps', t.detectGps);
            setText('dataErrorText', t.errorLoad);
            setText('btnRetryData', t.retryBtn);
        }

        let userSettings = {
            alert_enabled: true,
            daily_digest: false,
            digest_time: "07:00",
            timezone: "auto",
            home_district_id: null,
            home_district_name: "—"
        };

        async function loadUserSettings() {
            const hasTgSession = Boolean(tg?.initData);
            if (!hasTgSession) {
                try {
                    const local = localStorage.getItem('havo_user_settings');
                    if (local) {
                        userSettings = Object.assign(userSettings, JSON.parse(local));
                    }
                } catch(e) {}
                renderSettingsUI();
                updateCurrentDistrictIcon();
                return;
            }

            try {
                const res = await tgFetch(`/api/miniapp/settings?lang=${currentLang}`);
                if (res.ok) {
                    userSettings = await res.json();
                    if (!currentDistrictId && !startParam) {
                        const targetId = userSettings.district_id || userSettings.home_district_id;
                        if (targetId) {
                            currentDistrictId = targetId;
                            cloudSet('havo_current_district_id', targetId);
                        }
                    }
                    renderSettingsUI();
                    updateCurrentDistrictIcon();
                }
            } catch(e) {
                console.error("Sozlamalarni yuklashda xatolik:", e);
            }
        }

        function renderSettingsUI() {
            const alertToggle = document.getElementById('settingAlertToggle');
            const digestToggle = document.getElementById('settingDigestToggle');
            const homeNameEl = document.getElementById('settingsHomeName');
            const tzSelect = document.getElementById('settingTimezoneSelect');

            if (alertToggle) alertToggle.checked = !!userSettings.alert_enabled;
            if (digestToggle) digestToggle.checked = !!userSettings.daily_digest;
            if (homeNameEl) homeNameEl.textContent = (userSettings.home_district_name || '—').split(',')[0].trim();
            if (tzSelect) tzSelect.value = userSettings.timezone || 'auto';

            document.querySelectorAll('.time-pill').forEach(btn => {
                const tm = btn.getAttribute('data-time');
                if (tm === userSettings.digest_time) {
                    btn.className = "time-pill py-1.5 rounded-xl text-xs font-bold bg-sky-600 text-white shadow-md transition";
                } else {
                    btn.className = "time-pill py-1.5 rounded-xl text-xs font-bold bg-white/10 text-white/80 hover:bg-white/20 transition";
                }
            });

            const schedSec = document.getElementById('settingsScheduleSection');
            if (schedSec) {
                if (userSettings.daily_digest) {
                    schedSec.classList.remove('opacity-40', 'pointer-events-none');
                } else {
                    schedSec.classList.add('opacity-40', 'pointer-events-none');
                }
            }
        }

        async function saveSettings(partialUpdate) {
            haptic('selection');
            userSettings = Object.assign(userSettings, partialUpdate);
            renderSettingsUI();

            try {
                localStorage.setItem('havo_user_settings', JSON.stringify(userSettings));
            } catch(e) {}

            if (tg?.initData) {
                try {
                    const res = await tgFetch(`/api/miniapp/settings?lang=${currentLang}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(partialUpdate)
                    });
                    if (res.ok) {
                        const data = await res.json();
                        if (data.settings) {
                            userSettings = data.settings;
                            renderSettingsUI();
                        }
                    }
                } catch(e) {
                    console.error("Sozlamalarni saqlashda xatolik:", e);
                }
            }

            const toast = document.getElementById('settingsSaveToast');
            if (toast) {
                toast.classList.remove('opacity-0');
                setTimeout(() => toast.classList.add('opacity-0'), 1500);
            }
        }

        function onSettingToggle(type) {
            if (type === 'alert') {
                const val = document.getElementById('settingAlertToggle').checked;
                saveSettings({ alert_enabled: val });
            } else if (type === 'digest') {
                const val = document.getElementById('settingDigestToggle').checked;
                saveSettings({ daily_digest: val });
            }
        }

        function setDigestTime(timeStr) {
            saveSettings({ digest_time: timeStr });
        }

        function onTimezoneChange(tzVal) {
            saveSettings({ timezone: tzVal });
        }

        function setHomeToCurrentDistrict() {
            const curDistName = document.getElementById('currentDistrictName')?.textContent || '—';
            saveSettings({ home_district_id: Number(currentDistrictId), home_district_name: curDistName });
        }

        function clearHomeDistrict() {
            saveSettings({ clear_home: true, home_district_id: null, home_district_name: '—' });
        }

        function openSettingsModal() {
            haptic('light');
            loadUserSettings();
            const modal = document.getElementById('settingsModal');
            const card = document.getElementById('settingsModalCard');
            activeModal = 'settings';
            syncTelegramBackButton();
            modal.classList.remove('hidden');
            setTimeout(() => {
                modal.classList.remove('opacity-0');
                card.classList.remove('translate-y-full');
            }, 10);
        }

        function closeSettingsModal() {
            haptic('light');
            const modal = document.getElementById('settingsModal');
            const card = document.getElementById('settingsModalCard');
            if (activeModal === 'settings') activeModal = null;
            syncTelegramBackButton();
            modal.classList.add('opacity-0');
            card.classList.add('translate-y-full');
            setTimeout(() => {
                modal.classList.add('hidden');
            }, 300);
        }

        function toggleLangMenu(event) {
            if (event) event.stopPropagation();
            haptic('light');
            const menu = document.getElementById('langDropdownMenu');
            const chevron = document.getElementById('langChevron');
            const isHidden = menu.classList.contains('hidden');
            if (isHidden) {
                menu.classList.remove('hidden');
                chevron.classList.add('rotate-180');
            } else {
                menu.classList.add('hidden');
                chevron.classList.remove('rotate-180');
            }
        }

        function closeLangMenu() {
            const menu = document.getElementById('langDropdownMenu');
            const chevron = document.getElementById('langChevron');
            if (menu && !menu.classList.contains('hidden')) {
                menu.classList.add('hidden');
                chevron?.classList.remove('rotate-180');
            }
        }

        function selectLang(lang) {
            closeLangMenu();
            if (currentLang === lang) return;
            changeLang(lang);
        }

        document.addEventListener('click', (e) => {
            const container = document.getElementById('langMenuContainer');
            if (container && !container.contains(e.target)) {
                closeLangMenu();
            }
        });

        function setWeatherTheme(weatherCode, isNight = false) {
            const body = document.body;
            body.className = body.className.replace(/theme-[a-z\-]+/g, '').trim();

            if (isNight) {
                body.classList.add('theme-clear-night');
                setTgColors('#0f172a', '#020617');
                return;
            }

            if ([0, 1].includes(weatherCode)) {
                body.classList.add('theme-clear-day');
                setTgColors('#0284c7', '#0369a1');
            } else if ([2, 3].includes(weatherCode)) {
                body.classList.add('theme-clouds');
                setTgColors('#475569', '#1e293b');
            } else if ([51, 53, 55, 61, 63, 65, 80, 81, 82, 95].includes(weatherCode)) {
                body.classList.add('theme-rain');
                setTgColors('#1e293b', '#0f172a');
            } else {
                body.classList.add('theme-fog');
                setTgColors('#3f3f46', '#27272a');
            }
        }

        function setLoadingState(isLoading) {
            const pill = document.getElementById('topLoadingIndicator');
            const refBtn = document.getElementById('refreshBtn');
            const iconSvg = refBtn?.querySelector('svg');
            if (isLoading) {
                if (pill) {
                    pill.classList.remove('opacity-0', '-translate-y-4', 'pointer-events-none');
                    pill.classList.add('opacity-100', 'translate-y-0');
                }
                if (iconSvg) iconSvg.classList.add('animate-spin');
            } else {
                if (pill) {
                    pill.classList.add('opacity-0', '-translate-y-4', 'pointer-events-none');
                    pill.classList.remove('opacity-100', 'translate-y-0');
                }
                if (iconSvg) iconSvg.classList.remove('animate-spin');
            }
        }

        async function loadData() {
            setLoadingState(true);
            document.getElementById('dataErrorBanner')?.classList.add('hidden');
            const qDist = currentDistrictId ? `&district_id=${currentDistrictId}` : '';
            const qStart = !currentDistrictId && startParam ? `&start_param=${encodeURIComponent(startParam)}` : '';

            try {
                const res = await tgFetch(`/api/miniapp/data?lang=${currentLang}${qDist}${qStart}`);
                if (!res.ok) throw new Error("HTTP error " + res.status);
                const data = await res.json();
                if (!currentDistrictId && data.district?.id) {
                    currentDistrictId = data.district.id;
                }
                if (Array.isArray(data.saved_locations) && data.saved_locations.length > 0) {
                    const formatted = data.saved_locations.map(x => ({
                        id: x.district_id,
                        name: (x.name || '').split(',')[0].trim(),
                        country: x.country || '',
                        is_home: x.is_home
                    }));
                    cloudSet('havo_saved_locations', JSON.stringify(formatted));
                }
                renderUI(data);

                const hasSelected = data.has_selected_location || userSettings.home_district_id;
                if (!hasSelected) {
                    setTimeout(() => {
                        openDistrictModal();
                    }, 400);
                }
            } catch (err) {
                console.error("MiniApp yuklashda xatolik:", err);
                document.getElementById('dataErrorBanner')?.classList.remove('hidden');
            } finally {
                setLoadingState(false);
            }
        }

        function renderUI(data) {
            const { district, air, weather, hourly, weekly } = data;
            const t = I18N[currentLang] || I18N.uz;

            const rawDistName = district.short_name || district.name || '';
            document.getElementById('currentDistrictName').textContent = rawDistName.split(',')[0].trim();
            if (data.has_selected_location || localStorage.getItem('havo_current_district_id')) {
                saveLocationToList({ id: district.id, name: rawDistName });
            }
            updateCurrentDistrictIcon();

            const nowH = new Date().getHours();
            const isNight = (weather.is_day !== undefined) ? !weather.is_day : (nowH < 6 || nowH >= 20);
            const heroIconEl = document.getElementById('weatherIconHero');
            if (heroIconEl) {
                heroIconEl.innerHTML = WeatherIcons.get(weather.weather_code, isNight, 'w-24 h-24');
            }
            document.getElementById('weatherTemp').innerHTML = `<span>${Math.round(weather.temp)}</span><span class="text-4xl font-normal mt-1 text-white/80">°</span>`;
            document.getElementById('weatherCondition').textContent = weather.description || weather.condition;
            document.getElementById('tempRange').textContent = `${t.max}: ${Math.round(weather.temp_max)}° • ${t.min}: ${Math.round(weather.temp_min)}°`;
            document.getElementById('feelsLike').textContent = `${t.feelsLike}: ${Math.round(weather.feels_like)}°`;

            setWeatherTheme(weather.weather_code, isNight);

            document.getElementById('aqiNumber').textContent = air.aqi;
            const badge = document.getElementById('aqiLevelBadge');
            badge.textContent = air.level_name;
            badge.style.backgroundColor = `${air.color}35`;
            badge.style.color = air.color;
            badge.style.borderColor = `${air.color}50`;

            if (data.smart_advice && data.smart_advice.items && data.smart_advice.items.length >= 3) {
                const adv = data.smart_advice.items;
                const cIcon = document.getElementById('advIconClothing');
                const cText = document.getElementById('advTextClothing');
                const oIcon = document.getElementById('advIconOutdoors');
                const oText = document.getElementById('advTextOutdoors');
                const hIcon = document.getElementById('advIconHealth');
                const hText = document.getElementById('advTextHealth');
                if (cIcon) cIcon.textContent = adv[0].icon || '🧥';
                if (cText) cText.textContent = adv[0].text;
                if (oIcon) oIcon.textContent = adv[1].icon || '🌤';
                if (oText) oText.textContent = adv[1].text;
                if (hIcon) hIcon.textContent = adv[2].icon || '🌿';
                if (hText) hText.textContent = adv[2].text;
            } else {
                const hText = document.getElementById('advTextHealth');
                if (hText) hText.textContent = air.advice;
            }
            document.getElementById('aqiUpdatedTime').textContent = air.updated_at || '--:--';

            const aqiCenterIcon = document.getElementById('aqiGaugeCenterIcon');
            if (aqiCenterIcon) {
                aqiCenterIcon.innerHTML = WeatherIcons.getAqiCenterLeaf(air.color);
            }

            const circle = document.getElementById('aqiProgressCircle');
            const percent = Math.min(1, air.aqi / 300);
            const offset = 251.2 - (percent * 251.2);
            circle.style.stroke = air.color;
            circle.style.strokeDashoffset = offset;

            document.getElementById('valPm25').innerHTML = `${air.pm2_5 !== null ? air.pm2_5 : '—'} <span class="text-[10px] text-white/60 font-normal">µg/m³</span>`;
            document.getElementById('valPm10').innerHTML = `${air.pm10 !== null ? air.pm10 : '—'} <span class="text-[10px] text-white/60 font-normal">µg/m³</span>`;

            const hourlyEl = document.getElementById('hourlyContainer');
            if (hourly && hourly.length > 0) {
                let seenTomorrow = false;
                let prevHour = -1;

                hourlyEl.innerHTML = hourly.map(item => {
                    const hourNum = parseInt(item.time.split(':')[0], 10);
                    if (item.is_tomorrow || (prevHour !== -1 && hourNum < prevHour)) {
                        seenTomorrow = true;
                    }
                    prevHour = hourNum;
                    const isTomorrow = item.is_tomorrow || seenTomorrow;
                    const isItemNight = item.is_day !== undefined ? !item.is_day : (hourNum < 6 || hourNum >= 20);

                    let dayBadge = t.today;
                    let badgeClass = 'text-white/45 font-semibold';
                    let cardBg = 'bg-white/5 border border-white/5';

                    if (item.is_now) {
                        dayBadge = '●';
                        badgeClass = 'text-sky-300 font-black';
                        cardBg = 'bg-white/25 border border-white/35 shadow-md';
                    } else if (isTomorrow) {
                        dayBadge = t.tomorrow;
                        badgeClass = 'text-amber-300 font-bold';
                        cardBg = 'bg-white/5 border border-amber-300/30 shadow-sm shadow-amber-500/5';
                    }

                    const hourlyIconSvg = WeatherIcons.get(item.weather_code ?? weather.weather_code, isItemNight, 'w-8 h-8');

                    return `
                    <div class="flex-shrink-0 w-[68px] py-2.5 px-1.5 rounded-2xl flex flex-col items-center justify-between text-center transition ${cardBg}">
                        <div class="flex flex-col items-center w-full leading-tight">
                            <span class="text-[9px] ${badgeClass} uppercase tracking-tight truncate w-full">${escHtml(dayBadge)}</span>
                            <span class="text-[11px] font-bold ${item.is_now ? 'text-white' : 'text-white/85'} mt-0.5">${escHtml(item.is_now ? t.now : item.time)}</span>
                        </div>
                        <div class="w-8 h-8 my-1 flex items-center justify-center">
                            ${hourlyIconSvg}
                        </div>
                        <span class="text-sm font-bold font-sans">${Math.round(item.temp)}°</span>
                        ${item.pop > 10 ? `<span class="text-[9px] font-bold text-sky-300 mt-0.5 flex items-center gap-0.5 justify-center">${AppIcons.dropSmall}<span>${item.pop}%</span></span>` : ''}
                    </div>
                    `;
                }).join('');
            }

            const weeklyEl = document.getElementById('weeklyContainer');
            if (weekly && weekly.length > 0) {
                const allMin = Math.min(...weekly.map(d => d.temp_min));
                const allMax = Math.max(...weekly.map(d => d.temp_max));
                const range = Math.max(1, allMax - allMin);

                weeklyEl.innerHTML = weekly.map((day, idx) => {
                    let leftPct = Math.round(((day.temp_min - allMin) / range) * 100);
                    let widthPct = Math.round(((day.temp_max - day.temp_min) / range) * 100);

                    widthPct = Math.max(16, widthPct);
                    if (leftPct + widthPct > 100) {
                        leftPct = Math.max(0, 100 - widthPct);
                    }

                    let dotHtml = '';
                    if (idx === 0) {
                        const cur = Number(weather.temp);
                        const clamped = Math.min(day.temp_max, Math.max(day.temp_min, cur));
                        const trackDotPct = range > 0 ? ((clamped - allMin) / range) * 100 : 50;
                        const safePct = Math.max(1, Math.min(99, trackDotPct));

                        dotHtml = `
                        <div class="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 z-20 pointer-events-none flex items-center justify-center" style="left: ${safePct}%;">
                            <div class="w-3.5 h-3.5 rounded-full bg-white/35 backdrop-blur-sm flex items-center justify-center ring-2 ring-white/50 shadow-[0_0_10px_rgba(255,255,255,0.9)]">
                                <div class="w-2 h-2 rounded-full bg-white"></div>
                            </div>
                        </div>`;
                    }

                    const isToday = idx === 0;
                    const dayLabel = isToday ? t.today : (idx === 1 ? t.tomorrow : day.day_name);
                    const weeklyIconSvg = WeatherIcons.get(day.weather_code ?? 0, false, 'w-6 h-6');

                    return `
                    <div class="py-2.5 flex items-center justify-between text-xs font-medium">
                        <span class="w-16 font-semibold truncate ${isToday ? 'text-sky-300 font-bold' : 'text-white'}">${escHtml(dayLabel)}</span>
                        <div class="w-8 h-8 flex items-center justify-center flex-shrink-0">
                            ${weeklyIconSvg}
                        </div>
                        <span class="w-10 text-right font-mono text-white/70 font-bold">${Math.round(day.temp_min)}°</span>
                        <div class="flex-1 mx-3 h-1.5 bg-white/10 rounded-full relative overflow-visible">
                            <div class="absolute h-full rounded-full bg-gradient-to-r from-sky-400 via-amber-300 to-orange-400" style="left: ${leftPct}%; width: ${widthPct}%;"></div>
                            ${dotHtml}
                        </div>
                        <span class="w-10 text-right font-mono text-white font-bold">${Math.round(day.temp_max)}°</span>
                    </div>
                    `;
                }).join('');
            }

            document.getElementById('valWindSpeed').textContent = weather.wind_speed;
            document.getElementById('valWindDir').textContent = weather.wind_dir || weather.wind_direction;
            document.getElementById('valWindCompass').textContent = `${weather.wind_deg}°`;

            document.getElementById('valHumidity').textContent = weather.humidity;
            document.getElementById('barHumidity').style.width = `${weather.humidity}%`;

            let humidDesc = t.humidityComfortGood;
            if (weather.humidity < 30) humidDesc = t.humidityComfortDry;
            else if (weather.humidity > 65) humidDesc = t.humidityComfortHumid;
            document.getElementById('valHumidityComfort').textContent = humidDesc;

            document.getElementById('valUv').textContent = weather.uv_index;
            document.getElementById('valUvDesc').textContent = weather.uv_category;

            document.getElementById('valSunrise').textContent = weather.sunrise;
            document.getElementById('valSunset').textContent = weather.sunset;
            document.getElementById('sunPosDot').style.left = `${Math.min(95, Math.max(5, weather.sun_progress * 100))}%`;

            document.getElementById('valPressureMmhg').textContent = weather.pressure_mmhg;
            document.getElementById('valPressureHpa').textContent = `${weather.pressure_hpa} hPa`;
        }

        async function loadDistrictsList() {
            try {
                const res = await tgFetch(`/api/miniapp/districts?lang=${currentLang}`);
                allDistricts = await res.json();
                updateCurrentDistrictIcon();
                updateStaticTexts();
                if (activeModal === 'district' && !(document.getElementById('districtSearchInput')?.value || '').trim()) {
                    renderLocationsDrawer();
                }
            } catch(e) {
                console.error("Hududlar ro'yxatini yuklashda xatolik:", e);
            }
        }

        function getSavedLocations() {
            try {
                const raw = localStorage.getItem('havo_saved_locations');
                if (raw) {
                    const parsed = JSON.parse(raw);
                    if (Array.isArray(parsed) && parsed.length > 0) return parsed;
                }
            } catch(e) {}
            return [];
        }

        async function saveLocationToList(item) {
            if (!item || !item.id) return;
            const shortName = (item.short_name || item.name || '').split(',')[0].trim();
            if (!shortName) return;
            let list = getSavedLocations();
            list = list.filter(x => Number(x.id) !== Number(item.id));
            list.unshift({ id: item.id, name: shortName });
            if (list.length > 8) list = list.slice(0, 8);
            cloudSet('havo_saved_locations', JSON.stringify(list));

            if (tg?.initData) {
                try {
                    await tgFetch('/api/miniapp/locations/save', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            district_id: Number(item.id),
                            is_home: false
                        })
                    });
                } catch(e) {}
            }
        }

        async function removeLocationFromList(event, id) {
            event.stopPropagation();
            haptic('light');
            let list = getSavedLocations();
            list = list.filter(x => Number(x.id) !== Number(id));
            cloudSet('havo_saved_locations', JSON.stringify(list));
            renderLocationsDrawer();

            if (tg?.initData) {
                try {
                    await tgFetch('/api/miniapp/locations/delete', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            district_id: Number(id)
                        })
                    });
                } catch(e) {}
            }
        }

        function updateCurrentDistrictIcon() {
            const el = document.getElementById('currentDistrictIcon');
            if (!el) return;
            const homeId = userSettings.home_district_id || (allDistricts.home ? allDistricts.home.id : null);
            const isHome = homeId && (Number(homeId) === Number(currentDistrictId));
            if (isHome) {
                el.className = "w-4 h-4 text-amber-300 flex items-center justify-center flex-shrink-0";
                el.innerHTML = AppIcons.home;
            } else {
                el.className = "w-4 h-4 text-rose-400 flex items-center justify-center flex-shrink-0";
                el.innerHTML = AppIcons.pin;
            }
        }

        function switchDistrictTab(tab) {
            haptic('selection');
            currentTab = tab;
            renderLocationsDrawer();
        }

        function renderLocationsDrawer() {
            const t = I18N[currentLang] || I18N.uz;
            const container = document.getElementById('districtListScroll');
            if (!container) return;

            const homeId = userSettings.home_district_id || (allDistricts.home ? allDistricts.home.id : null);
            const rawHomeName = userSettings.home_district_name || (allDistricts.home ? allDistricts.home.name : null);
            const homeName = rawHomeName ? rawHomeName.split(',')[0].trim() : null;

            const savedList = getSavedLocations();
            let html = '';

            html += `
            <div class="mb-3">
                <div class="text-[10px] font-bold text-amber-300 uppercase tracking-wider px-1 pb-1.5 flex items-center gap-1.5">
                    <span class="w-3.5 h-3.5 text-amber-300 flex items-center justify-center">${AppIcons.home}</span>
                    <span>${escHtml(t.myHomeTitle)}</span>
                </div>`;

            if (homeId && homeName && homeName !== '—') {
                const isHomeCurrent = Number(homeId) === Number(currentDistrictId);
                html += `
                <div onclick="selectDistrict(${Number(homeId)})" class="p-3 rounded-2xl bg-gradient-to-r from-amber-500/20 via-sky-600/20 to-indigo-600/20 border border-amber-400/40 flex items-center justify-between cursor-pointer active:scale-98 transition shadow-sm">
                    <div class="flex items-center gap-3">
                        <span class="w-8 h-8 rounded-xl bg-amber-400/25 text-amber-300 flex items-center justify-center flex-shrink-0">
                            ${AppIcons.home}
                        </span>
                        <div>
                            <div class="text-sm font-bold text-white">${escHtml(homeName)}</div>
                            <div class="text-[10px] text-amber-200/80">${escHtml(t.homeSubtitle)}</div>
                        </div>
                    </div>
                    ${isHomeCurrent ? `<span class="text-xs px-2.5 py-1 rounded-full bg-amber-400/30 text-amber-200 border border-amber-400/40 font-bold">${escHtml(t.activeBadge)}</span>` : `<span class="text-xs text-sky-300 font-semibold">${escHtml(t.select)}</span>`}
                </div>`;
            } else {
                html += `
                <div class="p-3 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-between text-white/50 text-xs">
                    <div class="flex items-center gap-2.5">
                        <span class="w-6 h-6 rounded-lg bg-white/10 text-white/40 flex items-center justify-center flex-shrink-0">${AppIcons.home}</span>
                        <span>${escHtml(t.noHomeSet)} — ${escHtml(t.setHomeHint)}</span>
                    </div>
                </div>`;
            }
            html += `</div>`;

            if (savedList.length > 0) {
                html += `
                <div class="mb-3">
                    <div class="text-[10px] font-bold text-sky-400 uppercase tracking-wider px-1 pb-1.5 flex items-center gap-1.5">
                        <span class="w-3.5 h-3.5 text-sky-400 flex items-center justify-center">${AppIcons.pin}</span>
                        <span>${escHtml(t.savedLocationsTitle)}</span>
                    </div>
                    <div class="flex flex-col gap-1.5">`;

                html += savedList.map(item => {
                    const isCur = Number(item.id) === Number(currentDistrictId);
                    const isThisHome = homeId && (Number(item.id) === Number(homeId));
                    return `
                    <div onclick="selectDistrict(${Number(item.id)})" class="p-3 rounded-xl flex items-center justify-between transition cursor-pointer ${isCur ? 'bg-sky-600/40 border border-sky-400/50 font-bold' : 'bg-white/5 hover:bg-white/10 text-white/80'}">
                        <div class="flex items-center gap-2.5 truncate">
                            <span class="w-4 h-4 ${isThisHome ? 'text-amber-300' : 'text-rose-400'} flex items-center justify-center flex-shrink-0">
                                ${isThisHome ? AppIcons.home : AppIcons.pin}
                            </span>
                            <span class="text-sm font-semibold truncate">${escHtml(item.name)}</span>
                        </div>
                        <div class="flex items-center gap-2 flex-shrink-0">
                            ${isCur ? `<span class="text-xs px-2 py-0.5 rounded-full bg-sky-400/30 text-sky-200 border border-sky-400/40 font-bold">${escHtml(t.activeBadge)}</span>` : `<span class="text-white/30 text-xs">${escHtml(t.select)}</span>`}
                            <button onclick="removeLocationFromList(event, ${Number(item.id)})" title="O'chirish" class="w-6 h-6 rounded-lg bg-white/5 hover:bg-red-500/20 text-white/40 hover:text-red-300 flex items-center justify-center transition">✕</button>
                        </div>
                    </div>`;
                }).join('');

                html += `</div></div>`;
            }

            const cityList = allDistricts.city || [];
            const regionList = allDistricts.regions || [];
            const activeList = currentTab === 'regions' ? regionList : cityList;
            if (cityList.length > 0 || regionList.length > 0) {
                html += `
                <div class="mt-1">
                    <div class="grid grid-cols-2 gap-1.5 bg-white/5 p-1 rounded-xl border border-white/10 mb-2">
                        <button onclick="switchDistrictTab('city')" class="py-1.5 rounded-lg text-[11px] font-bold transition ${currentTab === 'city' ? 'bg-sky-600 text-white shadow' : 'text-white/60 hover:text-white'}">${escHtml(t.tabCity)}</button>
                        <button onclick="switchDistrictTab('regions')" class="py-1.5 rounded-lg text-[11px] font-bold transition ${currentTab === 'regions' ? 'bg-sky-600 text-white shadow' : 'text-white/60 hover:text-white'}">${escHtml(t.tabRegions)}</button>
                    </div>
                    <div class="grid grid-cols-2 gap-1.5">`;

                html += activeList.map(d => {
                    const isCur = Number(d.id) === Number(currentDistrictId);
                    return `
                    <button onclick="selectDistrict(${Number(d.id)})" class="px-3 py-2 rounded-xl text-left text-xs font-semibold truncate transition border ${isCur ? 'bg-sky-600/40 border-sky-400/50 text-white' : 'bg-white/5 hover:bg-white/10 border-white/10 text-white/80'}">
                        ${escHtml(d.name)}
                    </button>`;
                }).join('');

                html += `</div></div>`;
            }

            container.innerHTML = html;
        }

        async function getCoordsViaTelegramOrBrowser() {
            if (tgSupports('8.0') && tg?.LocationManager) {
                try {
                    await new Promise((resolve) => {
                        if (tg.LocationManager.isInited) return resolve();
                        tg.LocationManager.init(() => resolve());
                    });
                    if (tg.LocationManager.isLocationAvailable) {
                        const loc = await new Promise((resolve, reject) => {
                            tg.LocationManager.getLocation((data) => {
                                if (data && typeof data.latitude === 'number' && typeof data.longitude === 'number') {
                                    resolve({ lat: data.latitude, lon: data.longitude });
                                } else {
                                    reject(new Error('Location denied'));
                                }
                            });
                        });
                        return loc;
                    }
                } catch (e) {
                    console.warn('Telegram LocationManager fallback:', e);
                }
            }
            if (navigator.geolocation) {
                return await new Promise((resolve, reject) => {
                    navigator.geolocation.getCurrentPosition(
                        (pos) => resolve({ lat: pos.coords.latitude, lon: pos.coords.longitude }),
                        (err) => reject(err),
                        { enableHighAccuracy: false, timeout: 8000 }
                    );
                });
            }
            throw new Error('Geolocation not supported');
        }

        async function detectMyLocation() {
            const t = I18N[currentLang] || I18N.uz;
            const btn = document.getElementById('btnDetectGps');
            const lbl = document.getElementById('lblDetectGps');
            haptic('light');
            if (btn) btn.disabled = true;
            if (lbl) lbl.textContent = t.detectingGps;
            try {
                const coords = await getCoordsViaTelegramOrBrowser();
                const res = await tgFetch(`/api/miniapp/select-coords?lang=${currentLang}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ lat: coords.lat, lon: coords.lon })
                });
                if (res.ok) {
                    const data = await res.json();
                    if (data.district?.id) {
                        currentDistrictId = data.district.id;
                        cloudSet('havo_current_district_id', data.district.id);
                        saveLocationToList({ id: data.district.id, name: data.district.short_name || data.district.name });
                        updateCurrentDistrictIcon();
                        closeDistrictModal();
                        loadData();
                        return;
                    }
                }
            } catch (e) {
                console.warn('GPS location error:', e);
                try {
                    if (tgSupports('6.2')) tg?.showAlert?.(t.gpsUnavailable);
                } catch(_) {}
            } finally {
                if (btn) btn.disabled = false;
                if (lbl) lbl.textContent = t.detectGps;
            }
        }

        let searchDebounceTimer = null;
        let globalSearchResults = [];

        function handleDistrictSearch(val) {
            clearTimeout(searchDebounceTimer);
            const query = (val || '').trim();

            if (!query) {
                document.getElementById('searchSectionHeader')?.classList.add('hidden');
                document.getElementById('searchSpinner')?.classList.add('hidden');
                renderLocationsDrawer();
                return;
            }

            document.getElementById('searchSectionHeader')?.classList.remove('hidden');
            const spinner = document.getElementById('searchSpinner');
            if (spinner) spinner.classList.remove('hidden');

            searchDebounceTimer = setTimeout(async () => {
                try {
                    const res = await tgFetch(`/api/miniapp/search?q=${encodeURIComponent(query)}&lang=${currentLang}`);
                    if (res.ok) {
                        globalSearchResults = await res.json();
                    } else {
                        globalSearchResults = [];
                    }
                } catch (e) {
                    globalSearchResults = [];
                } finally {
                    if (spinner) spinner.classList.add('hidden');
                    renderSearchResults();
                }
            }, 350);
        }

        function renderSearchResults() {
            const t = I18N[currentLang] || I18N.uz;
            const container = document.getElementById('districtListScroll');
            if (!container) return;

            if (globalSearchResults.length === 0) {
                container.innerHTML = `<div class="text-center py-8 text-white/40 text-xs">${escHtml(t.notFound)}</div>`;
                return;
            }

            let html = `
            <div class="text-[10px] font-bold text-amber-300 uppercase tracking-wider px-1 pt-1 pb-1 flex items-center gap-1.5">
                <span class="w-3.5 h-3.5 text-sky-400 flex items-center justify-center">${AppIcons.globe}</span>
                <span>${escHtml(t.globalResultsTitle)}</span>
            </div>
            <div class="flex flex-col gap-2">`;

            html += globalSearchResults.map((loc, idx) => {
                const shortCity = (loc.short_name || loc.name_uz || loc.name || '').split(',')[0].trim();
                const subtitle = [loc.admin_area, loc.country].filter(Boolean).join(', ');
                return `
                <div class="p-3 rounded-2xl bg-white/5 hover:bg-white/10 border border-white/10 flex items-center justify-between transition">
                    <div onclick="selectAndSaveLocation(${idx})" class="flex items-center gap-2.5 flex-1 truncate mr-2 cursor-pointer">
                        <span class="w-7 h-7 rounded-xl bg-sky-500/20 text-sky-400 flex items-center justify-center flex-shrink-0">
                            ${AppIcons.globe}
                        </span>
                        <div class="truncate">
                            <div class="text-xs font-bold text-white truncate">${escHtml(shortCity)}</div>
                            <div class="text-[10px] text-white/50 truncate">${escHtml(subtitle)}</div>
                        </div>
                    </div>
                    <div class="flex items-center gap-1.5 flex-shrink-0">
                        <button onclick="selectAndSetHome(${idx})" title="${escHtml(t.setAsHome)}" class="px-2.5 py-1.5 rounded-xl bg-amber-500/20 hover:bg-amber-500/40 border border-amber-400/40 text-[11px] font-bold text-amber-300 flex items-center gap-1 active:scale-95 transition">
                            <span class="w-3.5 h-3.5 flex items-center justify-center">${AppIcons.home}</span>
                            <span>${escHtml(t.setAsHome)}</span>
                        </button>
                        <button onclick="selectAndSaveLocation(${idx})" title="${escHtml(t.saveLocation)}" class="px-2.5 py-1.5 rounded-xl bg-sky-500/20 hover:bg-sky-500/40 border border-sky-400/40 text-[11px] font-bold text-sky-300 flex items-center gap-1 active:scale-95 transition">
                            <span class="w-3.5 h-3.5 flex items-center justify-center">${AppIcons.plus}</span>
                            <span>${escHtml(t.saveLocation)}</span>
                        </button>
                    </div>
                </div>`;
            }).join('');

            html += `</div>`;
            container.innerHTML = html;
        }

        async function selectAndSetHome(idx) {
            haptic('medium');
            const loc = globalSearchResults[idx];
            if (!loc) return;

            try {
                const res = await tgFetch(`/api/miniapp/select-location?lang=${currentLang}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(Object.assign({ set_as_home: true }, loc))
                });
                if (res.ok) {
                    const data = await res.json();
                    if (data.district) {
                        currentDistrictId = data.district.id;
                        cloudSet('havo_current_district_id', data.district.id);
                        userSettings.home_district_id = data.district.id;
                        userSettings.home_district_name = data.district.short_name || data.district.name;
                        userSettings.district_id = data.district.id;
                        saveLocationToList({ id: data.district.id, name: data.district.short_name });
                        updateCurrentDistrictIcon();
                        closeDistrictModal();
                        loadData();
                        return;
                    }
                }
            } catch(e) {
                console.error("Uy hududini saqlashda xatolik:", e);
            }
            closeDistrictModal();
            loadData();
        }

        async function selectAndSaveLocation(idx) {
            haptic('medium');
            const loc = globalSearchResults[idx];
            if (!loc) return;

            try {
                const res = await tgFetch(`/api/miniapp/select-location?lang=${currentLang}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(Object.assign({ set_as_home: false }, loc))
                });
                if (res.ok) {
                    const data = await res.json();
                    if (data.district) {
                        currentDistrictId = data.district.id;
                        cloudSet('havo_current_district_id', data.district.id);
                        userSettings.district_id = data.district.id;
                        saveLocationToList({ id: data.district.id, name: data.district.short_name });
                        updateCurrentDistrictIcon();
                        closeDistrictModal();
                        loadData();
                        return;
                    }
                }
            } catch(e) {
                console.error("Hududni saqlashda xatolik:", e);
            }
            closeDistrictModal();
            loadData();
        }

        function selectDistrict(id) {
            haptic('medium');
            currentDistrictId = id;
            cloudSet('havo_current_district_id', id);
            if (tg?.initData) {
                saveSettings({ district_id: Number(id) });
            }
            updateCurrentDistrictIcon();
            closeDistrictModal();
            loadData();
        }

        function openDistrictModal() {
            haptic('light');
            const searchInput = document.getElementById('districtSearchInput');
            if (searchInput) searchInput.value = '';
            document.getElementById('searchSectionHeader')?.classList.add('hidden');
            document.getElementById('searchSpinner')?.classList.add('hidden');

            renderLocationsDrawer();

            const modal = document.getElementById('districtModal');
            const card = document.getElementById('districtModalCard');
            activeModal = 'district';
            syncTelegramBackButton();
            modal.classList.remove('hidden');
            setTimeout(() => {
                modal.classList.remove('opacity-0');
                card.classList.remove('translate-y-full');
            }, 10);
        }

        function closeDistrictModal() {
            haptic('light');
            const modal = document.getElementById('districtModal');
            const card = document.getElementById('districtModalCard');
            if (activeModal === 'district') activeModal = null;
            syncTelegramBackButton();
            modal.classList.add('opacity-0');
            card.classList.add('translate-y-full');
            setTimeout(() => {
                modal.classList.add('hidden');
            }, 300);
        }

        function changeLang(lang) {
            haptic('selection');
            currentLang = lang;
            cloudSet('ekoradar_lang', lang);
            if (tg?.initData) {
                saveSettings({ language: lang });
            }
            updateStaticTexts();
            loadDistrictsList();
            loadUserSettings();
            loadData();
        }

        function refreshData() {
            haptic('medium');
            loadData();
            loadUserSettings();
        }

        function closeMiniApp() {
            if (tg) {
                tg.close();
            } else {
                window.history.back();
            }
        }

        document.getElementById('districtModal')?.addEventListener('click', (e) => {
            if (e.target.id === 'districtModal') closeDistrictModal();
        });
        document.getElementById('settingsModal')?.addEventListener('click', (e) => {
            if (e.target.id === 'settingsModal') closeSettingsModal();
        });

        window.addEventListener('DOMContentLoaded', async () => {
            try {
                const cloudLang = await cloudGet('ekoradar_lang');
                if (cloudLang && ['uz', 'ru', 'en'].includes(cloudLang)) {
                    currentLang = cloudLang;
                }
                if (!startParam && !currentDistrictId) {
                    const cloudDist = await cloudGet('havo_current_district_id');
                    if (cloudDist) currentDistrictId = cloudDist;
                }
            } catch(e) {}
            try { updateStaticTexts(); } catch(e) { console.error('updateStaticTexts error:', e); }
            try { loadDistrictsList(); } catch(e) { console.error('loadDistrictsList error:', e); }
            try { loadUserSettings(); } catch(e) { console.error('loadUserSettings error:', e); }
            try { loadData(); } catch(e) { console.error('loadData error:', e); }
        });
    </script>
</body>
</html>
"""
