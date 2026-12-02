import asyncio
from collections import defaultdict
from datetime import UTC, datetime, tzinfo
import logging
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select

from app.bot.keyboards import air_kb, alert_kb
from app.core.messages import format_alert_message, format_digest_message
from app.models import District, User
from app.services.air_quality import ProviderError, get_current_reading
from app.services.messaging import send_many
from app.services.users import deactivate_users
from app.services.weather import get_current_weather
from app.tasks.celery_app import celery_app
from app.tasks.runtime import task_context

log = logging.getLogger(__name__)


def _parse_digest_time(digest_time: str | None) -> tuple[int, int]:
    try:
        parts = (digest_time or "07:00").strip().split(":", 1)
        hh = int(parts[0]) % 24
        mm = int(parts[1]) % 60 if len(parts) > 1 and parts[1].isdigit() else 0
        return hh, mm
    except (ValueError, IndexError):
        return 7, 0


def _parse_digest_hour(digest_time: str | None) -> int:
    return _parse_digest_time(digest_time)[0]


async def _resolve_user_digest_tz(
    user: User,
    district: District,
    ctx: Any,
    weather_cache: dict[int, Any],
) -> tzinfo:
    raw_tz = getattr(user, "timezone", None)
    if raw_tz and raw_tz != "auto":
        try:
            return ZoneInfo(raw_tz)
        except Exception:
            pass

    # O'zbekiston tumanlari va viloyatlari uchun (loc- emas) standart mintaqa Asia/Tashkent
    if not (district.slug or "").startswith("loc-"):
        return ctx.settings.tz

    if district.id not in weather_cache:
        try:
            weather_cache[district.id] = await get_current_weather(
                ctx.redis,
                district,
                ctx.settings.owm_api_key,
                ttl_minutes=ctx.settings.reading_ttl_minutes,
            )
        except Exception:
            weather_cache[district.id] = None

    weather = weather_cache[district.id]
    if weather is not None and hasattr(weather, "tz"):
        return weather.tz
    return ctx.settings.tz


@celery_app.task(name="notify.district_alert")
def send_district_alert(district_id: int, aqi: int, pm2_5: float | None) -> dict[str, int]:
    return asyncio.run(_send_district_alert(district_id, aqi, pm2_5))


async def _send_district_alert(district_id: int, aqi: int, pm2_5: float | None) -> dict[str, int]:
    from sqlalchemy import func

    async with task_context(need_bot=True) as ctx, ctx.session_factory() as session:
        district = await session.get(District, district_id)
        if district is None:
            return {"sent": 0, "failed": 0, "blocked": 0}

        # Ogohlantirish foydalanuvchining uy hududi (yoki agar uy belgilanmagan bo'lsa joriy hududi) bo'yicha yuboriladi
        users = (
            await session.scalars(
                select(User).where(
                    func.coalesce(User.home_district_id, User.district_id) == district_id,
                    User.alert_enabled.is_(True),
                    User.is_active.is_(True),
                )
            )
        ).all()
        web_app_url = ctx.settings.miniapp_url or None
        messages = [
            (
                user.telegram_id,
                format_alert_message(user.language, district.name(user.language), aqi=aqi, pm2_5=pm2_5),
                alert_kb(user.language, district.id, web_app_url=web_app_url),
            )
            for user in users
        ]
        result = await send_many(ctx.bot, messages)
        await deactivate_users(session, result.blocked)
        await session.commit()

    log.info(
        "Ogohlantirish (%s, AQI %s): %d yuborildi, %d bloklagan, %d xato",
        district.slug,
        aqi,
        result.sent,
        len(result.blocked),
        result.failed,
    )
    return {"sent": result.sent, "failed": result.failed, "blocked": len(result.blocked)}


@celery_app.task(name="notify.daily_digest")
def send_daily_digest(target_time: str | None = None) -> dict[str, int]:
    return asyncio.run(_send_daily_digest(target_time))


async def _send_daily_digest(
    target_time: str | None = None,
    *,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    current_utc = now_utc or datetime.now(UTC)
    explicit_minutes: int | None = None
    if target_time is not None:
        exp_h, exp_m = _parse_digest_time(target_time)
        explicit_minutes = exp_h * 60 + exp_m

    async with task_context(need_bot=True) as ctx, ctx.session_factory() as session:
        candidates = (
            await session.scalars(
                select(User).where(
                    User.daily_digest.is_(True),
                    User.is_active.is_(True),
                    or_(User.home_district_id.is_not(None), User.district_id.is_not(None)),
                )
            )
        ).all()

        if not candidates:
            log.info("Ertalabki xabar: obuna bo'lgan faol foydalanuvchilar yo'q")
            return {"sent": 0, "failed": 0, "blocked": 0}

        weather_cache: dict[int, Any] = {}
        eligible: list[tuple[User, District, str]] = []

        for user in candidates:
            target_district = user.home_district or user.district
            if target_district is None:
                continue

            user_tz = await _resolve_user_digest_tz(user, target_district, ctx, weather_cache)
            user_local_now = current_utc.astimezone(user_tz)
            today_local = user_local_now.strftime("%Y-%m-%d")
            if user.last_digest_date == today_local:
                continue

            user_h, user_m = _parse_digest_time(user.digest_time)
            user_target_min = user_h * 60 + user_m
            check_min = (
                explicit_minutes
                if explicit_minutes is not None
                else (user_local_now.hour * 60 + user_local_now.minute)
            )
            # Tanlangan daqiqa kelganidan keyin 60 daqiqalik oyna ichida yuboriladi (kechikkan/uyqu holati uchun ham)
            if 0 <= (check_min - user_target_min) < 60:
                eligible.append((user, target_district, today_local))

        if not eligible:
            return {"sent": 0, "failed": 0, "blocked": 0}

        # Foydalanuvchilarni qabul qiluvchi hudud bo'yicha guruhlaymiz
        by_district: dict[int, list[tuple[User, District, str]]] = defaultdict(list)
        for user, dist, today_local in eligible:
            by_district[dist.id].append((user, dist, today_local))

        messages: list[tuple[int, str, Any]] = []
        sent_date_by_tg_id: dict[int, tuple[User, str]] = {}

        for district_id, group in by_district.items():
            district = group[0][1]
            try:
                reading = await get_current_reading(
                    session,
                    ctx.redis,
                    ctx.provider,
                    district,
                    ttl_minutes=ctx.settings.reading_ttl_minutes,
                )
            except ProviderError as exc:
                log.warning("%s: ertalabki xabar o'tkazib yuborildi: %s", district.slug, exc)
                continue

            weather = weather_cache.get(district_id)
            if weather is None and district_id not in weather_cache:
                try:
                    weather = await get_current_weather(
                        ctx.redis, district, ctx.settings.owm_api_key, ttl_minutes=ctx.settings.reading_ttl_minutes
                    )
                except Exception as exc:
                    log.warning("%s: ertalabki xabarda ob-havo olinmadi: %s", district.slug, exc)

            for user, dist, today_local in group:
                switch_dist = None
                is_home = False
                other_name = None
                if user.home_district_id and user.district_id and user.home_district_id != user.district_id:
                    switch_dist = user.district
                    is_home = True
                    other_name = user.district.name(user.language)
                elif user.home_district_id:
                    is_home = True

                kb = air_kb(
                    user.language,
                    dist.id,
                    switch_district=switch_dist,
                    is_home=is_home,
                    web_app_url=ctx.settings.miniapp_url or None,
                )
                text = format_digest_message(
                    user.language,
                    dist.name(user.language),
                    aqi=reading.aqi,
                    weather=weather,
                    is_home=is_home,
                    other_district_name=other_name,
                )
                messages.append((user.telegram_id, text, kb))
                sent_date_by_tg_id[user.telegram_id] = (user, today_local)

        await session.commit()  # get_current_reading yangi o'lchovlarni yozgan bo'lishi mumkin

        result = await send_many(ctx.bot, messages)
        for tg_id in result.sent_ids:
            pair = sent_date_by_tg_id.get(tg_id)
            if pair is not None:
                u, d_str = pair
                u.last_digest_date = d_str
        await deactivate_users(session, result.blocked)
        await session.commit()

    log.info(
        "Ertalabki xabar (%s): %d yuborildi, %d bloklagan",
        target_time or current_utc.isoformat(timespec="minutes"),
        result.sent,
        len(result.blocked),
    )
    return {"sent": result.sent, "failed": result.failed, "blocked": len(result.blocked)}
