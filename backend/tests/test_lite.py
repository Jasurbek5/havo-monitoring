"""Yengil rejim (Docker, PostgreSQL, Redis va Celery'siz): kesh, jadval, baza va ilovaning ishga tushishi."""

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.api.main import app
from app.config import Settings, get_settings
from app.core.memory_cache import MemoryCache
from app.db.lite import init_lite_db
from app.db.session import dispose_engine, make_engine
from app.models import District, User
from app.tasks import air_quality as air_tasks
from app.tasks import background
from app.tasks.lite import next_daily_run
from tests.test_tasks import _add_user, task_env  # noqa: F401  (fixture)

TASHKENT = ZoneInfo("Asia/Tashkent")


# --- Xotiradagi kesh ---------------------------------------------------------


async def test_memory_cache_get_set_and_expiry():
    now = [100.0]
    cache = MemoryCache(clock=lambda: now[0])

    assert await cache.get("k") is None
    await cache.set("k", "v", ex=60)
    await cache.set("forever", "x")
    assert await cache.get("k") == "v"

    now[0] = 159.9
    assert await cache.get("k") == "v"
    now[0] = 160.0  # muddati tugadi
    assert await cache.get("k") is None
    assert await cache.get("forever") == "x"
    assert await cache.ping() is True


# --- Jadval ------------------------------------------------------------------


def test_next_daily_run_before_and_after_the_hour():
    # Toshkent UTC+5: 06:30 mahalliy = 01:30 UTC
    before = datetime(2026, 10, 11, 1, 30, tzinfo=UTC)
    assert next_daily_run(before, 7, TASHKENT) == datetime(2026, 10, 11, 7, 0, tzinfo=TASHKENT)

    after = datetime(2026, 10, 11, 3, 0, tzinfo=UTC)  # 08:00 mahalliy
    assert next_daily_run(after, 7, TASHKENT) == datetime(2026, 10, 12, 7, 0, tzinfo=TASHKENT)

    exactly = datetime(2026, 10, 11, 2, 0, tzinfo=UTC)  # roppa-rosa 07:00: keyingisi ertaga
    assert next_daily_run(exactly, 7, TASHKENT) == datetime(2026, 10, 12, 7, 0, tzinfo=TASHKENT)
    assert next_daily_run(exactly, 7, TASHKENT) - exactly == timedelta(hours=24)


async def test_spawn_runs_task_and_logs_errors_without_raising(caplog):
    done = []

    async def ok():
        done.append(1)

    async def boom():
        raise RuntimeError("kutilmagan")

    with caplog.at_level(logging.ERROR):
        await asyncio.gather(background.spawn(ok(), name="ok"), background.spawn(boom(), name="boom"))
    assert done == [1]
    assert "boom" in caplog.text
    assert not background._running  # tugagan vazifalar ro'yxatdan chiqadi


# --- Ogohlantirish yuborish usuli -------------------------------------------


async def test_dispatch_alert_uses_background_task_in_lite_and_celery_otherwise(monkeypatch):
    calls: list[tuple] = []

    async def fake_send(district_id, aqi, pm2_5):
        calls.append(("lite", district_id, aqi, pm2_5))

    queued: list[tuple] = []
    monkeypatch.setattr(air_tasks, "_send_district_alert", fake_send)
    monkeypatch.setattr(
        air_tasks, "send_district_alert", type("T", (), {"delay": lambda *a: queued.append(a[1:])})()
    )

    air_tasks._dispatch_alert(Settings(lite_mode=True), 7, 168, 80.0)
    await asyncio.gather(*background._running)
    assert calls == [("lite", 7, 168, 80.0)] and queued == []

    air_tasks._dispatch_alert(Settings(lite_mode=False), 8, 170, None)
    assert queued == [(8, 170, None)] and len(calls) == 1


async def test_lite_fetch_all_sends_alert_in_process_without_celery(task_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LITE_MODE", "true")
    get_settings.cache_clear()
    await _add_user(task_env.factory, 1, "chilonzor")
    task_env.provider.reading = task_env.provider.reading.__class__(
        aqi=168,
        pm2_5=80.0,
        pm10=90.0,
        recorded_at=task_env.provider.reading.recorded_at,
        source="fake",
    )

    result = await air_tasks._fetch_all()
    await asyncio.gather(*background._running)

    assert result["alerts"] == 12
    assert task_env.queued == []  # Celery'ga hech narsa ketmadi
    sent = [m for m in task_env.fake.requests if getattr(m, "chat_id", None) == 1]
    assert len(sent) == 1 and "168" in sent[0].text


# --- Baza --------------------------------------------------------------------


async def test_init_lite_db_creates_tables_and_seeds_idempotently(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'lite.db'}")
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        await init_lite_db(engine, factory)
        await init_lite_db(engine, factory)  # ikkinchi marta: dublikat yo'q
        async with factory() as s:
            assert await s.scalar(select(func.count()).select_from(District)) == 25
            assert await s.scalar(select(func.count()).select_from(User)) == 0
    finally:
        await engine.dispose()


async def test_sqlite_file_engine_uses_wal_and_foreign_keys(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'wal.db'}")
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text("PRAGMA journal_mode"))).scalar() == "wal"
            assert (await conn.execute(text("PRAGMA foreign_keys"))).scalar() == 1
    finally:
        await engine.dispose()


# --- Ilovaning ishga tushishi ------------------------------------------------


def test_app_starts_in_lite_mode_with_only_sqlite(tmp_path, monkeypatch, provider):
    db_file = tmp_path / "havo.db"
    monkeypatch.setenv("LITE_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("BOT_TOKEN", "")
    # Jadvalning birinchi so'rovi 5 soniyadan keyin; test undan oldin tugaydi, tarmoqqa chiqmaydi
    monkeypatch.setattr("app.api.main.build_provider", lambda settings: provider)
    get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            ready = client.get("/health/ready")
            assert ready.status_code == 200
            assert ready.json() == {"database": "ok", "cache": "ok"}
            assert client.get("/health").json() == {"status": "ok"}
            # Admin panel himoyalangan: parolsiz 401 qaytaradi
            assert client.get("/admin").status_code == 401
            assert client.get("/admin", auth=("wrong", "badpass")).status_code == 401

            # To'g'ri login/parol bilan kirish:
            admin_resp = client.get("/admin", auth=("admin", "admin123"))
            assert admin_resp.status_code == 200
            assert "Havo Monitoringi" in admin_resp.text
            api_resp = client.get("/admin/api/users", auth=("admin", "admin123"))
            assert api_resp.status_code == 200
            assert "total" in api_resp.json()

            # Murojaatlar bo'limi ham himoyalangan va ishlaydi:
            assert client.get("/admin/complaints").status_code == 401
            cmp_page = client.get("/admin/complaints", auth=("admin", "admin123"))
            assert cmp_page.status_code == 200
            assert "Murojaatlar" in cmp_page.text
            cmp_api = client.get("/admin/api/complaints", auth=("admin", "admin123"))
            assert cmp_api.status_code == 200
            assert cmp_api.json()["total"] == 0

            # Hududlar va AQI bo'limi ham himoyalangan va ishlaydi:
            assert client.get("/admin/air").status_code == 401
            air_page = client.get("/admin/air", auth=("admin", "admin123"))
            assert air_page.status_code == 200
            assert "Hududlar va havo sifati" in air_page.text
            air_api = client.get("/admin/api/air", auth=("admin", "admin123"))
            assert air_api.status_code == 200
            assert air_api.json()["total_districts"] == 25
    finally:
        get_settings.cache_clear()
        asyncio.run(dispose_engine())

    with sqlite3.connect(db_file) as conn:
        assert conn.execute("select count(*) from districts").fetchone() == (25,)
        assert conn.execute("select count(*) from complaint_templates").fetchone() == (9,)
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {
        "users",
        "districts",
        "complaints",
        "complaint_messages",
        "complaint_templates",
        "air_quality_logs",
        "admin_users",
    } <= tables
    assert provider.calls == 0


def test_admin_complaints_templates_history_and_dedup(tmp_path, monkeypatch, provider):
    from aiogram.exceptions import TelegramForbiddenError
    from aiogram.methods import SendMessage
    from app.models import Complaint, ComplaintCategory, ComplaintStatus

    db_file = tmp_path / "complaints_admin.db"
    monkeypatch.setenv("LITE_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("BOT_TOKEN", "123456:FAKE_TEST_TOKEN")
    monkeypatch.setattr("app.api.main.build_provider", lambda settings: provider)
    get_settings.cache_clear()

    sent_calls: list[tuple[int, str]] = []
    block_next_send = [False]

    class FakeAdminBot:
        async def send_message(self, chat_id: int, text: str, **kwargs):
            if block_next_send[0]:
                raise TelegramForbiddenError(
                    method=SendMessage(chat_id=chat_id, text=text),
                    message="Forbidden: bot was blocked by the user",
                )
            sent_calls.append((chat_id, text))
            return None

    try:
        with TestClient(app) as client:
            app.state.bot = FakeAdminBot()
            from app.db.session import get_session_factory

            async def _seed():
                async with get_session_factory()() as s:
                    u_active = User(
                        telegram_id=1001,
                        username="ali_uz",
                        full_name="Ali Valiyev",
                        language="ru",
                        is_active=True,
                    )
                    u_blocked = User(
                        telegram_id=1002,
                        username="blocked_user",
                        full_name=None,
                        language="en",
                        is_active=False,
                    )
                    s.add_all([u_active, u_blocked])
                    await s.flush()
                    c1 = Complaint(
                        user_id=u_active.id,
                        category=ComplaintCategory.BURNING,
                        status=ComplaintStatus.NEW,
                        lat=41.3,
                        lon=69.2,
                        location_is_approx=False,
                        text="Chiqindi yoqilmoqda",
                    )
                    c2 = Complaint(
                        user_id=u_blocked.id,
                        category=ComplaintCategory.SMOKE_DUST,
                        status=ComplaintStatus.NEW,
                        lat=41.31,
                        lon=69.21,
                        location_is_approx=True,
                        text="Tutun chiqyapti",
                    )
                    s.add_all([c1, c2])
                    await s.commit()
                    return c1.id, c2.id

            c1_id, c2_id = asyncio.run(_seed())
            auth = ("admin", "admin123")

            # 1. HTML sahifada til, textarea, Tarix, Default xabarlar va faqat bloklagan userda qizil indikator
            page = client.get("/admin/complaints", auth=auth)
            assert page.status_code == 200
            assert "Til: <strong>Русский</strong>" in page.text
            assert "Til: <strong>English</strong>" in page.text
            assert 'class="dispatch-textarea"' in page.text
            assert "Default xabarlar" in page.text
            assert f"Tarix (0)" in page.text
            # Bloklanganlik indikatori faqat u_blocked (c2) qismida chiqishi kerak
            c1_section = page.text.split(f'id="cmp-user-{c1_id}"')[1].split("</td>")[0]
            c2_section = page.text.split(f'id="cmp-user-{c2_id}"')[1].split("</td>")[0]
            assert "blocked-dot" not in c1_section
            assert "Bloklagan" not in c1_section
            assert "blocked-dot" in c2_section
            assert "Bloklagan" in c2_section

            # 2. Default shablonlarni olish va tahrirlash
            tpl_resp = client.get("/admin/api/complaint-templates", auth=auth)
            assert tpl_resp.status_code == 200
            assert len(tpl_resp.json()["templates"]) == 9

            upd_tpl = client.post(
                "/admin/api/complaint-templates",
                auth=auth,
                json={
                    "items": [
                        {
                            "status": "in_progress",
                            "language": "ru",
                            "body": "Шаблон в работе\nВторая строка",
                        }
                    ]
                },
            )
            assert upd_tpl.status_code == 200

            # 3. Izoh bo'sh holda status o'zgartirilsa -> user tilidagi default shablon ketadi
            r1 = client.post(
                f"/admin/api/complaints/{c1_id}",
                auth=auth,
                json={"status": "in_progress", "admin_note": "", "notify_user": True},
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["notified"] is True
            assert d1["used_default_template"] is True
            assert d1["skipped_duplicate"] is False
            assert d1["history_count"] == 1
            assert len(sent_calls) == 1
            assert "Шаблон в работе\nВторая строка" in sent_calls[0][1]

            # 4. Qayta-qayta Saqlash bosilsa (o'zgarishsiz) -> takroriy xabar yuborilmaydi
            r_dup = client.post(
                f"/admin/api/complaints/{c1_id}",
                auth=auth,
                json={"status": "in_progress", "admin_note": "", "notify_user": True},
            )
            assert r_dup.status_code == 200
            assert r_dup.json()["notified"] is False
            assert r_dup.json()["skipped_duplicate"] is True
            assert len(sent_calls) == 1

            # 5. Yangi ko'p qatorli izoh yozib Saqlash -> Enterlar saqlangan holda yuboriladi
            r2 = client.post(
                f"/admin/api/complaints/{c1_id}",
                auth=auth,
                json={
                    "status": "resolved",
                    "admin_note": "1-qator\n\n2-qator <ok>",
                    "notify_user": True,
                },
            )
            assert r2.status_code == 200
            assert r2.json()["notified"] is True
            assert r2.json()["used_default_template"] is False
            assert r2.json()["history_count"] == 2
            assert len(sent_calls) == 2
            assert "1-qator\n\n2-qator &lt;ok&gt;" in sent_calls[1][1]

            # 6. Tarix API hammasini holati va matni bilan qaytaradi
            hist = client.get(f"/admin/api/complaints/{c1_id}/messages", auth=auth)
            assert hist.status_code == 200
            msgs = hist.json()["messages"]
            assert len(msgs) == 2
            assert msgs[0]["status"] == "in_progress"
            assert msgs[0]["is_default_template"] is True
            assert msgs[0]["message_text"] == "Шаблон в работе\nВторая строка"
            assert msgs[1]["status"] == "resolved"
            assert msgs[1]["is_default_template"] is False
            assert msgs[1]["message_text"] == "1-qator\n\n2-qator <ok>"

            # 7. Foydalanuvchi yuborish vaqtida botni bloklagan bo'lsa is_active=False ga o'tadi
            block_next_send[0] = True
            r_blk = client.post(
                f"/admin/api/complaints/{c1_id}",
                auth=auth,
                json={"status": "resolved", "admin_note": "Yana xabar", "notify_user": True},
            )
            assert r_blk.status_code == 200
            assert r_blk.json()["notified"] is False
            assert r_blk.json()["user_blocked"] is True
            assert r_blk.json()["history_count"] == 3

            page_after = client.get("/admin/complaints", auth=auth)
            c1_after = page_after.text.split(f'id="cmp-user-{c1_id}"')[1].split("</td>")[0]
            assert "blocked-dot" in c1_after
            assert "Bloklagan" in c1_after
    finally:
        if hasattr(app.state, "bot"):
            delattr(app.state, "bot")
        get_settings.cache_clear()
        asyncio.run(dispose_engine())


@pytest.mark.parametrize("lite", [True, False])
def test_settings_lite_flag_defaults_to_off(lite):
    assert Settings(lite_mode=lite).lite_mode is lite
    assert Settings().lite_mode is False


def test_settings_url_uses_render_external_url_fallback():
    s_empty = Settings(webhook_base_url="", render_external_url="")
    assert s_empty.base_url == ""
    assert s_empty.miniapp_url == ""
    assert s_empty.webhook_url == ""

    s_render = Settings(webhook_base_url="", render_external_url="https://ekoradar.onrender.com/")
    assert s_render.base_url == "https://ekoradar.onrender.com"
    assert s_render.miniapp_url == "https://ekoradar.onrender.com/app"
    assert s_render.webhook_url == "https://ekoradar.onrender.com/telegram/webhook"

    s_custom = Settings(
        webhook_base_url="https://api.ekoradar.uz/",
        render_external_url="https://ekoradar.onrender.com",
    )
    assert s_custom.base_url == "https://api.ekoradar.uz"
    assert s_custom.miniapp_url == "https://api.ekoradar.uz/app"
    assert s_custom.webhook_url == "https://api.ekoradar.uz/telegram/webhook"

