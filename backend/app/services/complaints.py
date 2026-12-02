import html
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.models import (
    Complaint,
    ComplaintCategory,
    ComplaintDeliveryStatus,
    ComplaintMessage,
    ComplaintStatus,
    ComplaintTemplate,
)

log = logging.getLogger(__name__)

SUPPORTED_LANGUAGES: tuple[str, ...] = ("uz", "ru", "en")

DEFAULT_COMPLAINT_TEMPLATES: dict[tuple[ComplaintStatus, str], str] = {
    (ComplaintStatus.NEW, "uz"): (
        "Murojaatingiz ro'yxatga olindi va mas'ul mutaxassislarga yo'naltirish uchun navbatga qo'yildi."
    ),
    (ComplaintStatus.IN_PROGRESS, "uz"): (
        "Murojaatingiz hozirda mutaxassislar tomonidan o'rganilmoqda.\n"
        "Tekshiruv yakunlangach sizga qo'shimcha ma'lumot beramiz."
    ),
    (ComplaintStatus.RESOLVED, "uz"): (
        "Murojaatingiz ko'rib chiqildi va hal etildi.\n"
        "Ekologik vaziyatni yaxshilashga qo'shgan hissangiz uchun rahmat!"
    ),
    (ComplaintStatus.NEW, "ru"): (
        "Ваше обращение зарегистрировано и поставлено в очередь на рассмотрение специалистам."
    ),
    (ComplaintStatus.IN_PROGRESS, "ru"): (
        "Ваше обращение сейчас рассматривается ответственными специалистами.\n"
        "По итогам проверки мы сообщим вам результат."
    ),
    (ComplaintStatus.RESOLVED, "ru"): (
        "Ваше обращение рассмотрено и решено.\n"
        "Спасибо за вклад в улучшение экологической обстановки!"
    ),
    (ComplaintStatus.NEW, "en"): (
        "Your report has been registered and queued for review by our specialists."
    ),
    (ComplaintStatus.IN_PROGRESS, "en"): (
        "Your report is currently under review by our team.\n"
        "We will update you once the inspection is complete."
    ),
    (ComplaintStatus.RESOLVED, "en"): (
        "Your report has been reviewed and resolved.\n"
        "Thank you for helping improve air quality and the environment!"
    ),
}


def normalize_multiline_text(value: str | None) -> str | None:
    """Satr oxirgi bo'shliqlarini tozalaydi, ichki Enter (yangi qator) larni saqlab qoladi."""
    if value is None:
        return None
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned or None


def normalize_lang(lang: str | None) -> str:
    code = (lang or "uz").lower()
    return code if code in SUPPORTED_LANGUAGES else "uz"


async def count_recent(
    session: AsyncSession, user_id: int, *, hours: int = 24, now: datetime | None = None
) -> int:
    """Foydalanuvchining oxirgi `hours` soatdagi murojaatlari soni (spamdan himoya)."""
    since = (now or datetime.now(UTC)) - timedelta(hours=hours)
    stmt = (
        select(func.count())
        .select_from(Complaint)
        .where(Complaint.user_id == user_id, Complaint.created_at >= since)
    )
    return int(await session.scalar(stmt) or 0)


async def create_complaint(
    session: AsyncSession,
    *,
    user_id: int,
    district_id: int | None,
    category: ComplaintCategory,
    lat: float,
    lon: float,
    location_is_approx: bool,
    text: str,
    photo_file_id: str | None,
    photo_path: str | None,
) -> Complaint:
    complaint = Complaint(
        user_id=user_id,
        district_id=district_id,
        category=category,
        lat=lat,
        lon=lon,
        location_is_approx=location_is_approx,
        text=text,
        photo_file_id=photo_file_id,
        photo_path=photo_path,
    )
    session.add(complaint)
    await session.flush()  # complaint.id shu yerda paydo bo'ladi
    return complaint


async def download_photo(bot: Bot, file_id: str, media_dir: str) -> str | None:
    """Rasmni serverga yuklab oladi va MEDIA_DIR ga nisbatan yo'lni qaytaradi.

    Telegram file_id'ning o'zi ham saqlanadi, shuning uchun yuklab olish muvaffaqiyatsiz
    bo'lsa murojaat baribir qabul qilinadi (None qaytadi).
    """
    relative = f"complaints/{uuid.uuid4().hex}.jpg"
    destination = Path(media_dir) / relative
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        await bot.download(file_id, destination=destination)
    except (TelegramAPIError, OSError) as exc:
        log.warning("Rasmni yuklab olib bo'lmadi: %r", exc)
        return None
    return relative


async def ensure_default_templates(session: AsyncSession) -> None:
    """Barcha (holat, til) juftliklari uchun default shablonlarni idempotent yaratadi."""
    existing_rows = (await session.execute(select(ComplaintTemplate.status, ComplaintTemplate.language))).all()
    existing_keys = {(row[0], row[1]) for row in existing_rows}
    added = False
    for (cmp_status, lang), body in DEFAULT_COMPLAINT_TEMPLATES.items():
        if (cmp_status, lang) not in existing_keys:
            session.add(ComplaintTemplate(status=cmp_status, language=lang, body=body))
            added = True
    if added:
        await session.commit()


async def get_complaint_templates(session: AsyncSession) -> list[ComplaintTemplate]:
    """Barcha default shablonlarni qaytaradi (zarur bo'lsa avval yaratadi)."""
    await ensure_default_templates(session)
    rows = (await session.scalars(select(ComplaintTemplate))).all()
    lang_order = {lang: idx for idx, lang in enumerate(SUPPORTED_LANGUAGES)}
    status_order = {
        ComplaintStatus.NEW: 0,
        ComplaintStatus.IN_PROGRESS: 1,
        ComplaintStatus.RESOLVED: 2,
    }
    return sorted(rows, key=lambda r: (lang_order.get(r.language, 99), status_order.get(r.status, 99)))


async def get_template_body(session: AsyncSession, cmp_status: ComplaintStatus, lang: str | None) -> str:
    """Berilgan holat va til uchun amaldagi default shablon matnini oladi."""
    norm_lang = normalize_lang(lang)
    await ensure_default_templates(session)
    tpl = await session.scalar(
        select(ComplaintTemplate).where(
            ComplaintTemplate.status == cmp_status,
            ComplaintTemplate.language == norm_lang,
        )
    )
    if tpl and normalize_multiline_text(tpl.body):
        return normalize_multiline_text(tpl.body) or ""
    return DEFAULT_COMPLAINT_TEMPLATES[(cmp_status, norm_lang)]


async def update_complaint_templates(
    session: AsyncSession,
    updates: list[tuple[ComplaintStatus, str, str]],
) -> list[ComplaintTemplate]:
    """Admin tahrirlagan default shablonlarni bazada yangilaydi."""
    await ensure_default_templates(session)
    existing = (await session.scalars(select(ComplaintTemplate))).all()
    by_key = {(item.status, item.language): item for item in existing}
    for cmp_status, raw_lang, raw_body in updates:
        lang = normalize_lang(raw_lang)
        body = normalize_multiline_text(raw_body)
        if not body:
            body = DEFAULT_COMPLAINT_TEMPLATES[(cmp_status, lang)]
        row = by_key.get((cmp_status, lang))
        if row is not None:
            row.body = body
        else:
            row = ComplaintTemplate(status=cmp_status, language=lang, body=body)
            session.add(row)
            by_key[(cmp_status, lang)] = row
    await session.commit()
    return await get_complaint_templates(session)


def build_complaint_telegram_message(
    *,
    complaint_id: int,
    cmp_status: ComplaintStatus,
    lang: str | None,
    body_text: str,
    is_default_template: bool,
) -> str:
    """Murojaat holati o'zgarganda foydalanuvchiga Telegram HTML xabarini tayyorlaydi."""
    norm_lang = normalize_lang(lang)
    status_label = t(norm_lang, f"status_{cmp_status.value}")
    escaped_body = html.escape(body_text)
    if is_default_template:
        note_block = f"\n\n{escaped_body}" if escaped_body else ""
    else:
        note_block = t(norm_lang, "cmp_admin_note_line", note=escaped_body) if escaped_body else ""
    return t(
        norm_lang,
        "cmp_status_updated",
        id=complaint_id,
        status=status_label,
        note=note_block,
    )


async def record_complaint_message(
    session: AsyncSession,
    *,
    complaint_id: int,
    cmp_status: ComplaintStatus,
    lang: str | None,
    message_text: str,
    is_default_template: bool,
    delivery_status: ComplaintDeliveryStatus,
) -> ComplaintMessage:
    entry = ComplaintMessage(
        complaint_id=complaint_id,
        status=cmp_status,
        language=normalize_lang(lang),
        message_text=message_text,
        is_default_template=is_default_template,
        delivery_status=delivery_status,
    )
    session.add(entry)
    await session.flush()
    return entry
