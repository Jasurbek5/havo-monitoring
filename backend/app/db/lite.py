"""Yengil rejimda bazani tayyorlash: jadvallarni yaratadi va hududlarni yozadi.

PostgreSQL'da buni Alembic va `python -m app.db.seed` qiladi; SQLite'da migratsiya shart emas.
Ikkalasi ham bir necha marta ishga tushirilsa xavfsiz.
"""

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.seed import seed_districts
from app.models import Base, User, UserLocation
from app.services.complaints import ensure_default_templates


async def init_lite_db(engine: AsyncEngine, factory: async_sessionmaker[AsyncSession]) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if engine.url.drivername.startswith("sqlite"):
            cols_result = await conn.execute(text("PRAGMA table_info(districts)"))
            cols = {row[1] for row in cols_result.fetchall()}
            if cols and "name_en" not in cols:
                await conn.execute(text("ALTER TABLE districts ADD COLUMN name_en VARCHAR(100)"))
            if cols and "country" not in cols:
                await conn.execute(text("ALTER TABLE districts ADD COLUMN country VARCHAR(100)"))
            if cols and "admin_area" not in cols:
                await conn.execute(text("ALTER TABLE districts ADD COLUMN admin_area VARCHAR(100)"))

            user_cols_result = await conn.execute(text("PRAGMA table_info(users)"))
            user_cols = {row[1] for row in user_cols_result.fetchall()}
            if user_cols and "home_district_id" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN home_district_id INTEGER REFERENCES districts(id)")
                )
            if user_cols and "digest_time" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN digest_time VARCHAR(5) DEFAULT '07:00'")
                )
            if user_cols and "timezone" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN timezone VARCHAR(32) DEFAULT 'auto'")
                )
            if user_cols and "username" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN username VARCHAR(64)")
                )
            if user_cols and "full_name" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN full_name VARCHAR(128)")
                )
            if user_cols and "last_digest_date" not in user_cols:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN last_digest_date VARCHAR(10)")
                )
        else:
            # PostgreSQL (Neon) ustunlarni xavfsiz qo'shish
            await conn.execute(text("ALTER TABLE districts ADD COLUMN IF NOT EXISTS name_en VARCHAR(100)"))
            await conn.execute(text("ALTER TABLE districts ADD COLUMN IF NOT EXISTS country VARCHAR(100)"))
            await conn.execute(text("ALTER TABLE districts ADD COLUMN IF NOT EXISTS admin_area VARCHAR(100)"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS home_district_id INTEGER REFERENCES districts(id)"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS digest_time VARCHAR(5) DEFAULT '07:00'"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS timezone VARCHAR(32) DEFAULT 'auto'"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(64)"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name VARCHAR(128)"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_digest_date VARCHAR(10)"))

            # complaints.category CHECK cheklovida 'tree_cutting' yo'q bo'lsa xavfsiz yangilaymiz
            pg_checks = (
                await conn.execute(
                    text(
                        "SELECT conname, pg_get_constraintdef(oid) "
                        "FROM pg_constraint "
                        "WHERE conrelid = 'complaints'::regclass AND contype = 'c'"
                    )
                )
            ).fetchall()
            needs_cat_upgrade = False
            old_cat_constraints: list[str] = []
            for conname, condef in pg_checks:
                if "category" in (condef or "") and "tree_cutting" not in (condef or ""):
                    needs_cat_upgrade = True
                    old_cat_constraints.append(conname)
            if needs_cat_upgrade:
                for conname in old_cat_constraints:
                    safe_name = conname.replace('"', '""')
                    await conn.execute(text(f'ALTER TABLE complaints DROP CONSTRAINT IF EXISTS "{safe_name}"'))
                await conn.execute(
                    text(
                        "ALTER TABLE complaints ADD CONSTRAINT ck_complaints_complaintcategory "
                        "CHECK (category IN ('burning', 'industrial', 'smoke_dust', 'transport', 'tree_cutting', 'other'))"
                    )
                )

    async with factory() as session:
        await seed_districts(session)
        await ensure_default_templates(session)
        # Oldingi deploylarda xatolik bilan NULL bo'lib qolgan foydalanuvchilarning joylashuvini tiklaymiz:
        chilonzor = await session.scalar(text("SELECT id FROM districts WHERE slug = 'chilonzor' LIMIT 1"))
        if chilonzor:
            await session.execute(
                text(
                    "UPDATE users SET district_id = :cid, home_district_id = COALESCE(home_district_id, :cid) "
                    "WHERE district_id IS NULL AND home_district_id IS NULL"
                ),
                {"cid": chilonzor},
            )
            await session.execute(
                text(
                    "UPDATE users SET home_district_id = district_id WHERE home_district_id IS NULL AND district_id IS NOT NULL"
                )
            )
            await session.execute(
                text(
                    "UPDATE users SET district_id = home_district_id WHERE district_id IS NULL AND home_district_id IS NOT NULL"
                )
            )
            await session.commit()

        # Saqlangan joyi (user_locations) bo'lmagan foydalanuvchilarning uy hududini avtomatik user_locations ga ham sinxronlash
        users_without_saved = (
            await session.scalars(
                select(User).where(
                    User.home_district_id.is_not(None),
                    ~User.saved_locations.any(),
                )
            )
        ).all()
        for u in users_without_saved:
            if u.home_district_id:
                session.add(
                    UserLocation(
                        user_id=u.id,
                        district_id=u.home_district_id,
                        is_home=True,
                        order=0,
                    )
                )
        if users_without_saved:
            await session.commit()
