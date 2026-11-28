"""Yengil rejim: Celery beat o'rniga API jarayonining ichida ishlaydigan jadval.

- havo ma'lumotini yangilash: ishga tushgandan bir oz keyin, so'ng har FETCH_INTERVAL_MINUTES da;
- ertalabki xabar: har kuni DAILY_DIGEST_HOUR:00 da (TIMEZONE bo'yicha).

Kutish devor soati (wall clock) bo'yicha tekshiriladi: noutbuk uyqu rejimiga o'tib uyg'onsa,
vaqt to'g'ri hisoblanadi.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, tzinfo

from app.config import Settings
from app.tasks.air_quality import _fetch_all
from app.tasks.notifications import _send_daily_digest

log = logging.getLogger(__name__)

FIRST_FETCH_DELAY_SECONDS = 5
SLEEP_STEP_SECONDS = 30.0
# Kompyuter uxlab, ertalabki xabar vaqti o'tib ketgach uyg'ongan bo'lsa, kech xabar yuborilmaydi
DIGEST_MAX_LATE = timedelta(hours=1)


def next_daily_run(now: datetime, hour: int, tz: tzinfo) -> datetime:
    """`now` dan keyingi birinchi HH:00 (tz bo'yicha)."""
    local = now.astimezone(tz)
    target = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    return target


def next_hourly_run(now: datetime) -> datetime:
    """`now` dan keyingi birinchi to'liq soat :00 (masalan 07:00, 08:00)."""
    return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


async def _sleep_until(target: datetime) -> None:
    while (remaining := (target - datetime.now(UTC)).total_seconds()) > 0:
        await asyncio.sleep(min(remaining, SLEEP_STEP_SECONDS))


async def _run_job(name: str, job: Callable[[], Awaitable[object]]) -> None:
    try:
        await job()
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Jadvaldagi vazifa xato bilan tugadi: %s", name)


async def _every(name: str, job: Callable[[], Awaitable[object]], interval: timedelta) -> None:
    target = datetime.now(UTC) + timedelta(seconds=FIRST_FETCH_DELAY_SECONDS)
    while True:
        await _sleep_until(target)
        await _run_job(name, job)
        target = datetime.now(UTC) + interval


DIGEST_CHECK_INTERVAL_SECONDS = 60
DIGEST_FIRST_CHECK_DELAY_SECONDS = 15


async def _hourly_digest(_tz: tzinfo | None = None) -> None:
    """Har daqiqada barcha faol obunachilar uchun o'z vaqt mintaqasida ertalabki xabarni tekshiradi.

    Tanlangan HH:MM daqiqasida aniq ishlaydi, Render qayta ishga tushsa yoki uyqudan
    uyg'onsa ham o'sha soat ichida yetkazib beradi; takror yuborish `users.last_digest_date`
    orqali oldini olinadi.
    """
    await asyncio.sleep(DIGEST_FIRST_CHECK_DELAY_SECONDS)
    while True:
        await _run_job("notify.daily_digest", lambda: _send_daily_digest(None))
        await asyncio.sleep(DIGEST_CHECK_INTERVAL_SECONDS)


async def run_lite_scheduler(settings: Settings) -> None:
    log.info(
        "Yengil jadval ishga tushdi: havo har %d daqiqada, ertalabki xabarnoma har %d soniyada tekshiriladi (%s)",
        settings.fetch_interval_minutes,
        DIGEST_CHECK_INTERVAL_SECONDS,
        settings.timezone,
    )
    await asyncio.gather(
        _every("air.fetch_all", _fetch_all, timedelta(minutes=settings.fetch_interval_minutes)),
        _hourly_digest(settings.tz),
    )
