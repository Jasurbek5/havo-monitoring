# 🍃 EkoRadar — Global Havo Sifati va Ob-havo Monitoringi Tizimi

Butun dunyo bo'ylab istalgan shahar va hududlar uchun havo sifati (**AQI, PM2.5, PM10**) hamda ob-havoni real vaqt rejimida monitoring qiluvchi, aholiga **Telegram Bot**, interaktiv **Telegram Mini App** va **Admin Dashboard** orqali xizmat ko'rsatuvchi zamonaviy ekotizim.

---

## 🌟 Asosiy imkoniyatlar

### 📱 1. Telegram Mini App (EkoRadar)
* **Apple Weather darajasidagi premium dizayn**: Glassmorphism, real-time yorug'lik va dinamik ob-havo holatiga mos fonlar.
* **3D Volumetrik SVG havo belgilari**: 3D yorqin quyosh, 3D hilol oyi (tun), yomg'ir, bulut va tuman effektlari.
* **Havo sifati indeksi (AQI)**: US EPA xalqaro standartlari bo'yicha hisoblanadi (PM2.5 va PM10 konsentratsiyasi bilan).
* **24 soatlik va 7 kunlik prognoz**:
  * Har soatlik harorat va ob-havo o'zgarishi.
  * 7 kunlik harorat diapazoni shkalasi (min/max) hamda Apple Weather uslubidagi nurlanuvchi marvarid indikator nuqtasi (*Live Pearl Dot Indicator*).
* **🧠 Aqlli tavsiyalar tizimi (Smart Advice Engine)**:
  * Harorat, shamol tezligi, yog'ingarchilik, namlik va AQI darajasini parallel tahlil qiladi.
  * 👕 *Kiyinish tavsiyasi*: Qanday kiyinish kerakligi (kurtka, yengil kiyim, soyabon va h.k.).
  * 🏃 *Ochiq havo faoliyati*: Sayr qilish, yugurish yoki sport bilan shug'ullanish xavfsizligi.
  * 🫁 *Salomatlik va shamollatish*: Niqob taqish zarurati, xonani shamollatish yoki havo tozalagichni yoqish maslahati.
* **🌍 Global qidiruv va ko'p joylashuvlarni saqlash (Saved Locations)**:
  * Istalgan shahar, tuman yoki davlatni bir zumda topish (OpenWeatherMap Geocoding API).
  * Bir nechta shaharlarni saqlab qo'yish (*Saqlangan joylar*).
  * Asosiy **Uy manzili**ni (*Home*) belgilash.
  * Barcha saqlangan joylar **Neon PostgreSQL** bazasida xavfsiz saqlanadi (telefon almashtirilsa ham yo'qolmaydi).

---

### 🤖 2. Telegram Bot (aiogram 3)
* **3 xil tilda to'liq qo'llab-quvvatlash**: 🇺🇿 O'zbekcha, 🇷🇺 Русский, 🇬🇧 English.
* **Global geolokatsiya**: Telegram orqali GPS lokatsiya yuborilganda reverse-geocoding orqali dunyoning istalgan nuqtasini aniqlash.
* **🔍 Shahar qidirish**: Shahar yoki tuman nomini yozish orqali tezkor topish.
* **Tezkor almashish (Smart Switcher)**: Foydalanuvchiga 1 bosishda o'z uyi va oxirgi qidirgan joyi o'rtasida almashish imkoniyati.
* **Avtomatik push-ogohlantirishlar**:
  * 🚨 **Xavfli havo xabari**: AQI > 150 darajaga yetganda foydalanuvchining uy manzili bo'yicha ogohlantirish yuboriladi.
  * ☀️ **Ertalabki xabarnoma (Daily Digest)**: Foydalanuvchi tanlagan vaqtda (masalan, 07:00, 08:00) kunlik ob-havo va havo sifati dayjesti.
* **Aholi murojaatlari (FSM)**:
  * Rasm, joylashuv, kategoriya va tavsif bilan ifloslanish haqida shikoyat qoldirish.
  * Spamdan himoya: har bir foydalanuvchi uchun kunlik 5 ta murojaat limiti.

---

### 📊 3. Admin Panel Dashboard (`/admin`)
* **Xavfsiz HTTP Basic Auth** orqali himoyalangan boshqaruv paneli.
* **🌍 Top Global Shaharlar statistikasi**: Foydalanuvchilar eng ko'p qaysi shaharlardan ekanligi bo'yicha real-time reyting (masalan: 🇺🇿 Toshkent, 🇰🇷 Seul, 🇹🇷 Istanbul).
* **Foydalanuvchilar monitoringi**:
  * Telegram ID, tanlagan tili, holati (faol / bloklagan).
  * Joriy joylashuvi va mamlakati (davlat bayrog'i bilan).
  * 🏠 Belgilangan uy manzili.
  * 📍 Foydalanuvchi saqlagan barcha shaharlar ro'yxati (badge teglari).
  * Xabarnomalar sozlamalari va qo'shilgan vaqti.
* **Tezkor qidiruv va filtr**: ID, shahar nomi, davlat yoki til bo'yicha saralash.
* **JSON API**: Dasturchilar uchun `/admin/api/users` orqali to'liq ma'lumotlarni JSON formatida olish.

---

## 🏗️ Arxitektura va Texnologiyalar

| Qism | Texnologiyalar | Vazifasi |
|---|---|---|
| **Backend API** | Python 3.12, FastAPI, Pydantic 2, Uvicorn | Yuqori tezlikdagi REST API, Webhook, Mini App backend |
| **Telegram Bot** | aiogram 3.x, FSM (Finite State Machine) | Asinxron Telegram bot, menyular, inline boshqaruv |
| **Ma'lumotlar bazasi** | PostgreSQL 16+ (Neon Serverless), SQLAlchemy 2 (asyncpg), Alembic | Relatsion saqlash, migratsiyalar, doimiy xotira |
| **Kesh va Rejalashtiruvchi** | In-Memory Cache / Upstash Redis, Asyncio Scheduler / Celery | Havo keshlarini saqlash, 30 daqiqalik ma'lumot yangilash |
| **Frontend (Mini App)** | HTML5, Tailwind CSS, Vanilla JS, Telegram WebApp SDK | Yengil, tezkor, o'rnatish shart bo'lmagan mobil interfeys |
| **Geocoding & Data** | OpenWeatherMap Air Pollution & Weather API, Open-Meteo | Havo sifati, 7 kunlik ob-havo, global qidiruv |

---

## 📁 Papkalar tuzilishi

```text
havo-monitoring/
├── docker-compose.yml              # Docker orqali to'liq stek (db, redis, api, worker, beat, nginx)
├── .env.example                    # Barcha parametrlar uchun namuna
├── users.json                      # Eksport qilingan foydalanuvchilar ma'lumotlari namunasi
├── backend/
│   ├── Dockerfile                  # Konteyner yaratish fayli
│   ├── requirements.txt            # Asosiy Python kutubxonalari
│   ├── requirements-lite.txt       # Yengil rejim kutubxonalari
│   ├── alembic.ini                 # Baza migratsiya konfiguratsiyasi
│   ├── alembic/
│   │   └── versions/               # Baza migratsiyalari (0001 dan 0005 gacha)
│   ├── app/
│   │   ├── config.py               # Pydantic Settings (.env o'qish)
│   │   ├── models/                 # SQLAlchemy modellari
│   │   │   ├── district.py         # District (Global shahar/hudud, mamlakat)
│   │   │   ├── user.py             # User (Telegram user, sozlamalar)
│   │   │   ├── user_location.py    # UserLocation (Saqlangan shaharlar)
│   │   │   ├── air_quality.py      # AirQualityLog (Tarixiy o'lchovlar)
│   │   │   └── complaint.py        # Complaint (Aholi murojaatlari)
│   │   ├── db/
│   │   │   ├── session.py          # Asinxron session factory
│   │   │   ├── seed_data.py        # Hududlar koordinatalari
│   │   │   └── lite.py             # Auto-migration & Neon DB init
│   │   ├── core/
│   │   │   ├── aqi.py              # US EPA AQI hisoblash algoritmi
│   │   │   ├── geo.py              # Haversine masofa hisoblash
│   │   │   ├── smart_advice.py     # Aqlli kiyinish va salomatlik tahlili
│   │   │   └── i18n/               # Ko'p tilli lug'atlar (uz, ru, en)
│   │   ├── services/
│   │   │   ├── air_quality.py      # OWM dan havo sifatini olish
│   │   │   ├── weather.py          # Ob-havo va haftalik prognoz
│   │   │   ├── geocoding.py        # Shahar qidirish va GPS reverse-geocoding
│   │   │   └── districts.py        # Joylashuvlarni saqlash/o'chirish logikasi
│   │   ├── bot/
│   │   │   ├── factory.py          # Bot va Dispatcher yaratish
│   │   │   ├── keyboards.py        # Inline va Reply tugmalar
│   │   │   └── handlers/           # air, weather, districts, settings, complaint
│   │   ├── api/
│   │   │   ├── main.py             # FastAPI asosiy ilovasi
│   │   │   ├── miniapp.py          # Mini App HTML va REST API lari
│   │   │   └── admin.py            # Admin Dashboard HTML va JSON API
│   │   └── tasks/                  # Fon vazifalari (monitoring, alert, digest)
│   └── tests/                      # Avtomatik pytest testlari
```

---

## 🚀 Ishga tushirish yo'llari

### 1-usul. Render.com + Neon.tech (Bulutda bepul ishga tushirish — Tavsiya etiladi)

Loyiha **Render Free** va **Neon PostgreSQL Free** bilan 100% bepul ishlashga to'liq moslashtirilgan.

1. **Neon.tech** dan bepul hisob ochib, yangi PostgreSQL bazasi yarating va `Connection String`ni oling:
   ```text
   postgresql+asyncpg://user:password@ep-xyz.neon.tech/neondb?ssl=require
   ```
2. **Render.com** da yangi *Web Service* oching va GitHub repozitoriyangizni ulang:
   * **Environment**: `Python 3`
   * **Build Command**: `pip install -r backend/requirements.txt`
   * **Start Command**: `cd backend && uvicorn app.api.main:app --host 0.0.0.0 --port $PORT`
3. Render boshqaruv panelidagi **Environment Variables** bo'limiga quyidagilarni kiriting:
   * `BOT_TOKEN`: @BotFather dan olingan bot tokeni
   * `OWM_API_KEY`: OpenWeatherMap bepul API kaliti
   * `DATABASE_URL`: Neon PostgreSQL ulanish manzili (`postgresql+asyncpg://...`)
   * `LITE_MODE`: `true` (FastAPI ichidagi asinxron fon xizmatidan foydalanish uchun)
   * `BOT_MODE`: `polling` (yoki domeningiz bo'lsa `webhook`)
   * `WEBHOOK_BASE_URL`: Render'dagi ilovangiz manzili (masalan: `https://sizning-app.onrender.com`)
   * `ADMIN_USERNAME`: Admin login
   * `ADMIN_PASSWORD`: Admin parol

*Ilova avtomatik tarzda jadvallarni va xavfsiz migratsiyalarni Neon bazasida yaratadi va ishga tushadi!*

---

### 2-usul. Docker Compose (To'liq ishlab chiqarish steki)

Serverda (Ubuntu/Debian) to'liq Docker muhitida ishlatish uchun:

```bash
# 1. Repozitoriyani yuklab oling
git clone https://github.com/Jasurbek5/havo-monitoring.git
cd havo-monitoring

# 2. Sozlamalarni to'ldiring
cp .env.example .env
nano .env  # BOT_TOKEN, OWM_API_KEY, POSTGRES_PASSWORD ni kiriting

# 3. Konteynerlarni ishga tushiring
docker compose up -d --build

# 4. Jurnallarni ko'rish
docker compose logs -f api worker
```

---

### 3-usul. Lokal kompyuterda ishlab chiqish (Lokal Dev)

```bash
cd havo-monitoring/backend

# Virtual muhit yaratish
python -m venv .venv

# Windows uchun:
.venv\Scripts\activate
# Linux/Mac uchun:
source .venv/bin/activate

# Kutubxonalarni o'rnatish
pip install -r requirements-dev.txt

# .env faylini yaratish
cp .env.lite.example .env
# .env ichida BOT_TOKEN va OWM_API_KEY ni ko'rsating

# Ishga tushirish
python -m uvicorn app.api.main:app --reload
```

---

## ⚙️ Muhim sozlamalar jadvali (`.env`)

| Parametr | Standart | Izoh |
|---|---|---|
| `BOT_TOKEN` | — | Telegram bot tokeni (@BotFather) |
| `BOT_MODE` | `polling` | `polling` (oddiy) yoki `webhook` (server domeni bilan) |
| `WEBHOOK_BASE_URL` | — | HTTPS domen (Mini App tugmasi va Webhook uchun kerak) |
| `OWM_API_KEY` | — | OpenWeatherMap API kaliti (Air Pollution & Weather uchun) |
| `DATABASE_URL` | — | PostgreSQL (`postgresql+asyncpg://...`) yoki SQLite |
| `LITE_MODE` | `false` | `true` bo'lsa Celery'siz asinxron ichki jadval ishlatiladi |
| `FETCH_INTERVAL_MINUTES`| `30` | Havo sifatini avtomatik qayta tekshirish oralig'i (daqiqa) |
| `ALERT_THRESHOLD` | `150` | Ogohlantirish yuboriladigan minimal AQI chegarasi |
| `ALERT_CLEAR_THRESHOLD`| `130` | Xavf bekor bo'lgan deb hisoblanadigan AQI chegarasi |
| `ADMIN_USERNAME` | `admin` | `/admin` paneliga kirish logini |
| `ADMIN_PASSWORD` | `admin123` | `/admin` paneliga kirish paroli |

---

## 🧪 Sinovlar va Testlar (Pytest)

Loyihada havo sifatini hisoblash, ob-havo tavsiyalari, Mini App endpointlari va bot oqimlari bo'yicha to'liq testlar mavjud:

```bash
cd backend
python -m pytest tests/test_miniapp.py -v
python -m pytest tests/test_smart_advice.py -v
python -m pytest tests/test_aqi.py -v
```

---

## 📄 Litsenziya

Ushbu loyiha ochiq kodli bo'lib, ta'lim, jamoatchilik ekologik monitoringi va erkin foydalanish uchun mo'ljallangan.
MIT License asosida tarqatiladi.
