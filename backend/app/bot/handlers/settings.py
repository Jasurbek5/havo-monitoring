"""Ogohlantirishlar, ertalabki xabar vaqti, uy hududi va til sozlamalari menyusi."""

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.helpers import safe_delete_message
from app.bot.keyboards import (
    cancel_loc_kb,
    digest_time_kb,
    home_settings_kb,
    language_kb,
    normalize_digest_time,
    settings_kb,
    timezone_display_name,
    timezone_kb,
)
from app.bot.states import LocationSearchForm
from app.core.i18n import all_translations, t
from app.models import User
from app.services.districts import save_user_location

router = Router(name="settings")


def format_settings_text(user: User, lang: str) -> str:
    def state(flag: bool) -> str:
        return t(lang, "state_on" if flag else "state_off")

    home_name = user.home_district.name(lang) if user.home_district else "—"
    digest_time = normalize_digest_time(user.digest_time)
    user_tz = getattr(user, "timezone", "auto")
    tz_label = timezone_display_name(user_tz, lang)
    return t(
        lang,
        "settings_title",
        alert_state=state(user.alert_enabled),
        digest_state=state(user.daily_digest),
        digest_time=digest_time,
        tz=tz_label,
        home=home_name,
    )


@router.message(F.text.in_(all_translations("btn_alerts")))
async def alerts_menu(message: Message, state: FSMContext, user: User, lang: str) -> None:
    await safe_delete_message(message)
    await state.clear()
    await message.answer(format_settings_text(user, lang), reply_markup=settings_kb(user, lang))


@router.message(F.text.in_(all_translations("btn_language")))
async def language_menu(message: Message, state: FSMContext, lang: str) -> None:
    await safe_delete_message(message)
    await state.clear()
    await message.answer(t(lang, "choose_language"), reply_markup=language_kb())


@router.callback_query(F.data.in_({"set:alert", "set:digest"}))
async def toggle_setting(call: CallbackQuery, user: User, lang: str) -> None:
    if user.district_id is None and user.home_district_id is None:
        await call.answer(t(lang, "need_district"), show_alert=True)
        return
    if call.data == "set:alert":
        user.alert_enabled = not user.alert_enabled
    else:
        user.daily_digest = not user.daily_digest

    if isinstance(call.message, Message):
        try:
            await call.message.edit_text(
                format_settings_text(user, lang),
                reply_markup=settings_kb(user, lang),
            )
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc):
                raise
    await call.answer()


@router.callback_query(F.data == "alert:mute")
async def mute_alerts_callback(call: CallbackQuery, user: User, lang: str) -> None:
    """Xavfli havo xabaridagi tugma orqali ogohlantirishlarni o'chirish."""
    user.alert_enabled = False
    await call.answer(t(lang, "alerts_muted_toast"))
    if isinstance(call.message, Message):
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass


@router.callback_query(F.data == "set:time")
async def choose_time_menu(call: CallbackQuery, user: User, lang: str) -> None:
    """Ertalabki xabar vaqtini tanlash menyusi."""
    await call.answer()
    if isinstance(call.message, Message):
        current_time = normalize_digest_time(user.digest_time)
        await call.message.edit_text(
            t(lang, "choose_digest_time"),
            reply_markup=digest_time_kb(current_time, lang),
        )


@router.callback_query(F.data.startswith("time:pick:"))
async def pick_digest_time(call: CallbackQuery, user: User, lang: str) -> None:
    """Yangi ertalabki xabar vaqtini saqlash."""
    raw_time = (call.data or "").removeprefix("time:pick:")
    new_time = normalize_digest_time(raw_time)
    user.digest_time = new_time
    await call.answer(t(lang, "digest_time_set", time=new_time))
    if isinstance(call.message, Message):
        await call.message.edit_text(
            format_settings_text(user, lang),
            reply_markup=settings_kb(user, lang),
        )


@router.callback_query(F.data == "set:tz")
async def choose_timezone_menu(call: CallbackQuery, user: User, lang: str) -> None:
    """Vaqt mintaqasini tanlash menyusi."""
    await call.answer()
    if isinstance(call.message, Message):
        current_tz = getattr(user, "timezone", "auto")
        await call.message.edit_text(
            t(lang, "choose_timezone"),
            reply_markup=timezone_kb(current_tz, lang),
        )


@router.callback_query(F.data.startswith("tz:pick:"))
async def pick_timezone(call: CallbackQuery, user: User, lang: str) -> None:
    """Yangi vaqt mintaqasini saqlash."""
    new_tz = (call.data or "").split(":", 2)[2]
    user.timezone = new_tz
    tz_label = timezone_display_name(new_tz, lang)
    await call.answer(t(lang, "timezone_set", tz=tz_label))
    if isinstance(call.message, Message):
        await call.message.edit_text(
            format_settings_text(user, lang),
            reply_markup=settings_kb(user, lang),
        )


@router.callback_query(F.data == "set:home")
async def home_menu(call: CallbackQuery, user: User, lang: str) -> None:
    """Uy hududi sozlamasi menyusi."""
    await call.answer()
    home_name = user.home_district.name(lang) if user.home_district else "—"
    if isinstance(call.message, Message):
        await call.message.edit_text(
            t(lang, "home_title", name=home_name),
            reply_markup=home_settings_kb(user, lang),
        )


@router.callback_query(F.data == "home:set_current")
async def set_current_as_home(call: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    """Hozirgi ko'rilayotgan hududni uy qilib belgilash."""
    if user.district:
        user.home_district_id = user.district_id
        await save_user_location(session, user.id, user.district_id, is_home=True)
        toast_text = t(lang, "home_district_set", name=user.district.name(lang)).replace("<b>", "").replace("</b>", "")
        await call.answer(toast_text)
    else:
        await call.answer(t(lang, "need_district"), show_alert=True)
    if isinstance(call.message, Message):
        await call.message.edit_text(
            format_settings_text(user, lang),
            reply_markup=settings_kb(user, lang),
        )


@router.callback_query(F.data == "home:clear")
async def clear_home_district(call: CallbackQuery, user: User, lang: str) -> None:
    """Uy hududini bekor qilish."""
    user.home_district_id = None
    await call.answer(t(lang, "home_district_cleared"))
    if isinstance(call.message, Message):
        await call.message.edit_text(
            format_settings_text(user, lang),
            reply_markup=settings_kb(user, lang),
        )


@router.callback_query(F.data.in_({"home:search", "home:choose_list"}))
async def choose_home_from_search(
    call: CallbackQuery, state: FSMContext, lang: str
) -> None:
    """Uy hududini qidiruv orqali tanlash."""
    await call.answer()
    if isinstance(call.message, Message):
        await state.set_state(LocationSearchForm.waiting_for_query)
        await state.update_data(target_mode="set_home")
        prompt_msg = await call.message.answer(
            t(lang, "ask_search_city"),
            reply_markup=cancel_loc_kb(lang),
        )
        await state.update_data(prompt_msg_id=prompt_msg.message_id)


@router.callback_query(F.data == "set:back")
async def back_to_settings(call: CallbackQuery, user: User, lang: str) -> None:
    """Asosiy sozlamalar menyusiga qaytish."""
    await call.answer()
    if isinstance(call.message, Message):
        await call.message.edit_text(
            format_settings_text(user, lang),
            reply_markup=settings_kb(user, lang),
        )
