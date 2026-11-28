from unittest.mock import patch
from httpx import ASGITransport, AsyncClient
import pytest

from app.api.main import app
import app.db.session as session_module


@pytest.mark.asyncio
async def test_miniapp_html_endpoint():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/app")
        assert res.status_code == 200
        assert "text/html" in res.headers.get("content-type", "")
        assert "Havo & Ob-havo" in res.text
        assert "telegram-web-app.js" in res.text
        assert "aqiProgressCircle" in res.text
        assert "settingsBtn" in res.text
        assert "settingsModal" in res.text
        assert "weatherIconHero" in res.text
        assert "WeatherIcons" in res.text
        assert "AppIcons" in res.text
        assert "aqiGaugeCenterIcon" in res.text
        assert "cdn.tailwindcss.com" not in res.text
        assert "<style>" in res.text


@pytest.mark.asyncio
async def test_miniapp_districts_endpoint(seeded, session_factory):
    with patch.object(session_module, "_factory", session_factory):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/miniapp/districts?lang=uz")
            assert res.status_code == 200
            data = res.json()
            assert "city" in data
            assert "regions" in data
            assert len(data["city"]) >= 12
            assert len(data["regions"]) >= 13


@pytest.mark.asyncio
async def test_miniapp_data_endpoint(seeded, session_factory):
    with patch.object(session_module, "_factory", session_factory):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/miniapp/data?district_id=2&lang=uz")
            assert res.status_code == 200
            data = res.json()
            assert data["district"]["id"] == 2
            assert "Chilonzor" in data["district"]["name"]
            assert "aqi" in data["air"]
            assert "temp" in data["weather"]
            assert "is_day" in data["weather"]
            assert "hourly" in data
            assert "weekly" in data
            if data["hourly"]:
                assert "is_tomorrow" in data["hourly"][0]
                assert "weather_code" in data["hourly"][0]
                assert "is_day" in data["hourly"][0]
            if data["weekly"]:
                assert "weather_code" in data["weekly"][0]


@pytest.mark.asyncio
async def test_miniapp_settings_endpoint(seeded, session_factory):
    with patch.object(session_module, "_factory", session_factory):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Get default settings for non-existent user
            res = await client.get("/api/miniapp/settings?telegram_id=888888&lang=uz")
            assert res.status_code == 200
            data = res.json()
            assert data["telegram_id"] == 888888
            assert data["alert_enabled"] is True
            assert data["daily_digest"] is False

            # 2. Update settings via POST (including language & timezone)
            update_payload = {
                "telegram_id": 888888,
                "language": "en",
                "alert_enabled": False,
                "daily_digest": True,
                "digest_time": "08:00",
                "timezone": "Asia/Tashkent",
            }
            post_res = await client.post("/api/miniapp/settings?lang=en", json=update_payload)
            assert post_res.status_code == 200
            post_data = post_res.json()
            assert post_data["ok"] is True
            assert post_data["settings"]["language"] == "en"
            assert post_data["settings"]["alert_enabled"] is False
            assert post_data["settings"]["daily_digest"] is True
            assert post_data["settings"]["digest_time"] == "08:00"

            # 3. Verify changes persist on GET
            get_res = await client.get("/api/miniapp/settings?telegram_id=888888&lang=uz")
            assert get_res.status_code == 200
            saved = get_res.json()
            assert saved["language"] == "en"
            assert saved["alert_enabled"] is False
            assert saved["daily_digest"] is True
            assert saved["digest_time"] == "08:00"

            # 4. Invalid timezone or digest_time returns 422
            bad_tz = await client.post(
                "/api/miniapp/settings",
                json={"telegram_id": 888888, "timezone": "Invalid/Zone"},
            )
            assert bad_tz.status_code == 422
            bad_time = await client.post(
                "/api/miniapp/settings",
                json={"telegram_id": 888888, "digest_time": "25:99"},
            )
            assert bad_time.status_code == 422


@pytest.mark.asyncio
async def test_miniapp_init_data_hmac_enforcement(seeded, session_factory, monkeypatch):
    import hashlib
    import hmac
    import json
    import urllib.parse
    from app.config import get_settings

    bot_token = "123456:TEST-SECRET-TOKEN"
    monkeypatch.setenv("BOT_TOKEN", bot_token)
    get_settings.cache_clear()
    if hasattr(app.state, "settings"):
        delattr(app.state, "settings")

    user_json = json.dumps({"id": 777123, "first_name": "Ali"}, separators=(",", ":"))
    fields = {"auth_date": "1730000000", "query_id": "AAHdF6IQAAAAAN0XohDhrOrc", "user": user_json}
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    valid_init_data = urllib.parse.urlencode({**fields, "hash": sig})

    try:
        with patch.object(session_module, "_factory", session_factory):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Missing X-Telegram-Init-Data when BOT_TOKEN is set -> 401
                no_auth = await client.get("/api/miniapp/settings?telegram_id=777123")
                assert no_auth.status_code == 401

                # 2. Tampered initData -> 401
                tampered = await client.get(
                    "/api/miniapp/settings?telegram_id=777123",
                    headers={"X-Telegram-Init-Data": valid_init_data[:-4] + "0000"},
                )
                assert tampered.status_code == 401

                # 3. Valid HMAC initData -> 200 and ignores spoofed query telegram_id
                ok_res = await client.get(
                    "/api/miniapp/settings?telegram_id=999999",
                    headers={"X-Telegram-Init-Data": valid_init_data},
                )
                assert ok_res.status_code == 200
                assert ok_res.json()["telegram_id"] == 777123
    finally:
        monkeypatch.setenv("BOT_TOKEN", "")
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_miniapp_search_and_select_location(seeded, session_factory):
    with patch.object(session_module, "_factory", session_factory):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Test global search endpoint
            with patch("app.api.miniapp.search_locations") as mock_search:
                from app.services.geocoding import LocationResult
                mock_search.return_value = [
                    LocationResult(
                        name_uz="Istanbul",
                        name_ru="Стамбул",
                        name_en="Istanbul",
                        lat=41.0082,
                        lon=28.9784,
                        country="Turkey",
                    )
                ]
                search_res = await client.get("/api/miniapp/search?q=Istanbul&lang=uz")
                assert search_res.status_code == 200
                items = search_res.json()
                assert len(items) == 1
                assert "Istanbul" in items[0]["name"]

            # 2. Test select-location endpoint
            select_payload = {
                "name_uz": "Istanbul",
                "name_ru": "Стамбул",
                "name_en": "Istanbul",
                "lat": 41.0082,
                "lon": 28.9784,
                "country": "Turkey",
                "telegram_id": 888888,
                "set_as_home": True,
            }
            sel_res = await client.post("/api/miniapp/select-location?lang=uz", json=select_payload)
            assert sel_res.status_code == 200
            sel_data = sel_res.json()
            assert sel_data["ok"] is True
            assert sel_data["district"]["id"] is not None
            assert "Istanbul" in sel_data["district"]["name"]
            assert sel_data["is_home"] is True
            assert sel_data["home_district_id"] == sel_data["district"]["id"]

            # 3. Test select-coords GPS endpoint
            with patch("app.api.miniapp.reverse_geocode") as mock_rev:
                from app.services.geocoding import LocationResult
                mock_rev.return_value = LocationResult(
                    name_uz="Tokyo",
                    name_ru="Токио",
                    name_en="Tokyo",
                    lat=35.6762,
                    lon=139.6503,
                    country="Japan",
                )
                coords_res = await client.post(
                    "/api/miniapp/select-coords?lang=uz",
                    json={"lat": 35.6762, "lon": 139.6503, "telegram_id": 888888, "set_as_home": False},
                )
                assert coords_res.status_code == 200
                coords_data = coords_res.json()
                assert coords_data["ok"] is True
                assert "Tokyo" in coords_data["district"]["name"]

