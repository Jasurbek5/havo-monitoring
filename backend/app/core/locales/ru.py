"""Русские тексты. Отправляются в parse_mode HTML. Фигурные скобки только для {имя}."""

TEXTS: dict[str, str] = {
    # --- Общее ---
    "choose_language": "Tilni tanlang / Выберите язык / Choose language",
    "lang_set": "✅ Язык изменён: Русский",
    "welcome": (
        "Здравствуйте! 👋\n"
        "Я отслеживаю качество воздуха (AQI) и погоду, даю рекомендации для здоровья "
        "и принимаю обращения об экологических нарушениях."
    ),
    "welcome_ask_district": (
        "Здравствуйте! 👋\n"
        "Я <b>EkoRadar</b> — ваш помощник по качеству воздуха (AQI) и погоде.\n\n"
        "📍 Чтобы начать, отправьте геолокацию, найдите город через поиск или выберите из списка.\n"
        "<i>Локация определяется по всему миру.</i>"
    ),
    "welcome_back": "👋 С возвращением! Выберите нужный раздел в меню ниже.",
    "welcome_back_district": (
        "👋 <b>С возвращением!</b>\n"
        "📍 Текущий регион: <b>{district}</b>\n\n"
        "Выберите нужный раздел в меню ниже."
    ),
    "menu_hint": "Пожалуйста, пользуйтесь меню ниже.",
    "cancelled": "Отменено.",
    # --- Кнопки ---
    "btn_air": "🌫 Воздух и Погода",
    "btn_weather": "🌤 Полная погода",
    "btn_today_weather": "🌤 Полная погода на сегодня",
    "btn_weekly_weather": "📅 Прогноз на неделю (7 дней)",
    "btn_back_to_air": "⬅️ Общее состояние",
    "btn_back_to_today": "⬅️ Погода на сегодня",
    "btn_complaint": "📝 Оставить обращение",
    "btn_alerts": "🔔 Уведомления",
    "btn_district": "📍 Мой район",
    "btn_language": "🌐 Язык",
    "btn_refresh": "🔄 Обновить",
    "btn_miniapp": "📱 Мини-приложение",
    "btn_check_status": "🔄 Проверить состояние",
    "btn_mute_alerts": "🔕 Отключить оповещения",
    "btn_other_district": "📍 Другой регион",
    "btn_cancel": "❌ Отмена",
    "btn_skip": "⏭ Пропустить",
    "btn_confirm": "✅ Отправить",
    "btn_send_location": "📍 Отправить геолокацию",
    "btn_search_city": "🔍 Поиск города / района",
    "btn_choose_list": "🏙 Выбрать из списка",
    "btn_use_my_district": "📍 Использовать центр моего района",
    "btn_other_region": "Регионы ➡️",
    "btn_back_city": "⬅️ Город Ташкент",
    # --- Выбор района ---
    "ask_district": (
        "📍 Чтобы определить ваш район, отправьте геолокацию, воспользуйтесь поиском или выберите из списка.\n\n"
        "<i>Определение работает по всему миру.</i>"
    ),
    "choose_district": "🏙 Выберите район:",
    "ask_search_city": (
        "🔍 Введите название города или района для поиска:\n"
        "<i>Например: Самарканд, Ургут, Коканд, Хива, Стамбул, Москва...</i>"
    ),
    "search_results": "📍 Найденные локации. Выберите подходящую:",
    "search_not_found": "😕 Город или район с таким названием не найден.\nПопробуйте другое написание или отправьте геолокацию.",
    "district_set": "✅ Район сохранён: <b>{name}</b>",
    "district_set_first": (
        "✅ Район сохранён: <b>{name}</b>\n\n"
        "🏠 Этот регион автоматически назначен вашим <b>Домашним регионом</b>.\n"
        "<i>Утренняя сводка и предупреждения об опасном воздухе будут приходить именно по нему.</i>"
    ),
    "district_changed_notice": (
        "📍 Текущий регион: <b>{current}</b>\n"
        "🏠 Домашний регион: <b>{home}</b> <i>(уведомления приходят по нему)</i>"
    ),
    "district_detected": "✅ Район определён: <b>{name}</b>",
    "district_not_found": "Не удалось определить район по вашей геолокации. Воспользуйтесь поиском или выберите из списка.",
    "my_district": (
        "📍 Ваш район: <b>{name}</b>\n"
        "Чтобы изменить, отправьте геолокацию или выберите из списка."
    ),
    "need_district": "Сначала выберите ваш район.",
    # --- Качество воздуха ---
    "level_good": "Хорошее",
    "level_moderate": "Умеренное",
    "level_unhealthy": "Вредное",
    "level_dangerous": "Опасное",
    "advice_good": "• Воздух чистый. Можно гулять на свежем воздухе.",
    "advice_moderate": (
        "• Качество воздуха приемлемое.\n"
        "• Особо чувствительным людям лучше не находиться долго на улице."
    ),
    "advice_unhealthy": (
        "• Детям, пожилым людям и людям с болезнями дыхательных путей лучше реже выходить на улицу.\n"
        "• Не открывайте окна.\n"
        "• На улице носите маску (FFP2/N95)."
    ),
    "advice_dangerous": (
        "• По возможности оставайтесь дома.\n"
        "• Закройте окна, используйте очиститель воздуха.\n"
        "• Если выходите на улицу, носите маску FFP2/N95.\n"
        "• Не занимайтесь физическими упражнениями на открытом воздухе."
    ),
    "air_message": (
        "📍 <b>{district}</b>\n\n"
        "{emoji} <b>Качество воздуха: {level}</b>\n"
        "📊 AQI: <b>{aqi}</b>\n\n"
        "🔬 <b>Загрязнители</b>\n"
        "  • <b>PM2.5: {pm25}</b> µg/m³ <i>(мелкие частицы)</i>\n"
        "  • <b>PM10: {pm10}</b> µg/m³ <i>(крупная пыль)</i>\n\n"
        "<blockquote>💡 <b>Рекомендации</b>\n"
        "{advice}</blockquote>\n\n"
        "🕐 <i>Обновлено: {time}</i>"
    ),
    "air_weather_message": (
        "📍 <b>{district}</b>\n\n"
        "{weather_emoji} <b>{temp}°C</b> · {weather_desc}\n"
        "<i>Ощущается: {feels_like}°C · Влажность: {humidity}% · Ветер: {wind} м/с</i>\n\n"
        "{emoji} <b>Качество воздуха: {level}</b>\n"
        "📊 AQI: <b>{aqi}</b>  <i>(PM2.5: {pm25} · PM10: {pm10} µg/m³)</i>\n\n"
        "<blockquote>💡 <b>Рекомендация</b>\n"
        "{advice}</blockquote>\n\n"
        "🕐 <i>Обновлено: {time}</i>"
    ),
    "full_weather_message": (
        "🌤 <b>Погода сегодня · {district}</b>\n\n"
        "{weather_emoji} <b>{temp}°C</b> — <b>{weather_desc}</b>\n"
        "<i>Ощущается: {feels_like}°C · Мин {temp_min}°C / Макс {temp_max}°C</i>\n\n"
        "💧 Влажность: <b>{humidity}%</b>\n"
        "💨 Ветер: <b>{wind_speed} м/с</b> <i>({wind_dir})</i>\n"
        "⏱ Давление: <b>{pressure_mmhg} мм рт. ст.</b> <i>({pressure_hpa} гПа)</i>\n"
        "{sun_times}\n"
        "<blockquote>💡 <b>Совет</b>\n"
        "{weather_tip}</blockquote>\n\n"
        "🕐 <i>Обновлено: {time}</i>"
    ),
    "sun_times_format": "🌅 Солнце: <b>{sunrise}</b> — <b>{sunset}</b>\n",
    "weekly_weather_header": "📅 <b>Прогноз на 7 дней · {district}</b>\n\n",
    "weekly_weather_item": "• <b>{day_name}</b> <i>({date})</i> — {emoji} <b>{temp_max}° / {temp_min}°</b> · {condition}{precip}\n",
    "weekly_weather_precip": " · 🌧 {prob}%",
    "weather_unavailable": "Сейчас не удалось получить данные о погоде. Попробуйте чуть позже.",
    "air_stale": "\n\n⚠️ <i>Новые данные получить не удалось, показано последнее известное измерение.</i>",
    "air_unavailable": "Сейчас не удалось получить данные о воздухе. Попробуйте чуть позже.",
    "air_not_updated": "Данные ещё не обновились",
    "toast_updated": "✅ Обновлено",
    "pick_district_view": "Воздух в каком районе вы хотите посмотреть?",

    # --- Направления ветра ---
    "wind_n": "Северный",
    "wind_ne": "Северо-восточный",
    "wind_e": "Восточный",
    "wind_se": "Юго-восточный",
    "wind_s": "Южный",
    "wind_sw": "Юго-западный",
    "wind_w": "Западный",
    "wind_nw": "Северо-западный",

    # --- Дни недели ---
    "day_today": "Сегодня",
    "day_tomorrow": "Завтра",
    "weekday_0": "Понедельник",
    "weekday_1": "Вторник",
    "weekday_2": "Среда",
    "weekday_3": "Четверг",
    "weekday_4": "Пятница",
    "weekday_5": "Суббота",
    "weekday_6": "Воскресенье",

    # --- Погодные условия ---
    "weather_clear": "Ясно",
    "weather_mostly_clear": "В основном ясно",
    "weather_partly_cloudy": "Переменная облачность",
    "weather_cloudy": "Пасмурно",
    "weather_fog": "Туман",
    "weather_depositing_rime_fog": "Изморозь",
    "weather_light_drizzle": "Небольшая морось",
    "weather_moderate_drizzle": "Умеренная морось",
    "weather_dense_drizzle": "Густая морось",
    "weather_slight_rain": "Небольшой дождь",
    "weather_moderate_rain": "Дождь",
    "weather_heavy_rain": "Сильный дождь",
    "weather_slight_snow": "Небольшой снег",
    "weather_moderate_snow": "Снегопад",
    "weather_heavy_snow": "Сильный снегопад",
    "weather_snow_grains": "Снежные зерна",
    "weather_slight_showers": "Кратковременный дождь",
    "weather_moderate_showers": "Ливень",
    "weather_violent_showers": "Сильный ливень",
    "weather_snow_showers": "Снегопад с дождем",
    "weather_heavy_snow_showers": "Сильный снегопад с дождем",
    "weather_thunderstorm": "Гроза",
    "weather_thunderstorm_slight_hail": "Гроза с небольшим градом",
    "weather_thunderstorm_heavy_hail": "Сильная гроза с градом",

    # --- Умные советы ---
    "weather_tip_rain": "• На улице ожидается дождь. Не забудьте взять зонт! 🌧",
    "weather_tip_snow": "• Ожидается снег. Одевайтесь теплее и будьте осторожны на дорогах! ❄️",
    "weather_tip_cold": "• На улице прохладно. Одевайтесь теплее, чтобы не простудиться! 🧥",
    "weather_tip_hot": "• Жаркая погода. Пейте больше воды и избегайте прямых солнечных лучей! 🥤",
    "weather_tip_pleasant": "• Погода очень комфортная. Отличное время для прогулок на воздухе! 🌿",
    # --- Уведомления ---
    "alert_message": (
        "🔴 <b>Внимание: в районе {district} опасный уровень загрязнения воздуха!</b>\n\n"
        "📊 AQI: <b>{aqi}</b> · PM2.5: <b>{pm25}</b> µg/m³\n\n"
        "<blockquote>💡 <b>Рекомендация</b>\n"
        "{advice}</blockquote>\n\n"
        "<i>Нажмите кнопки ниже, чтобы проверить детали или отключить уведомления.</i>"
    ),
    "alerts_muted_toast": "🔕 Оповещения об опасном воздухе отключены",
    "digest_message": (
        "☀️ <b>Доброе утро!</b>\n"
        "📍 Район: <b>{district}</b>\n\n"
        "{emoji} Качество воздуха: <b>{level}</b>\n"
        "📊 AQI: <b>{aqi}</b>\n\n"
        "<blockquote>💡 <b>Рекомендация</b>\n"
        "{advice}</blockquote>"
        "{switch_hint}"
    ),
    "digest_message_home": (
        "☀️ <b>Доброе утро!</b>\n"
        "🏠 Домашний регион: <b>{district}</b>\n\n"
        "{emoji} Качество воздуха: <b>{level}</b>\n"
        "📊 AQI: <b>{aqi}</b>\n\n"
        "<blockquote>💡 <b>Рекомендация</b>\n"
        "{advice}</blockquote>"
        "{switch_hint}"
    ),
    "digest_message_weather": (
        "☀️ <b>Доброе утро!</b>\n"
        "📍 Район: <b>{district}</b>\n\n"
        "{weather_emoji} Погода сегодня: <b>{temp}°C</b> <i>({weather_desc})</i>\n"
        "<i>Мин {temp_min}°C / Макс {temp_max}°C</i>\n\n"
        "{emoji} Воздух: <b>{level}</b> · AQI: <b>{aqi}</b>\n\n"
        "<blockquote>💡 <b>Совет на день</b>\n"
        "{advice}\n{weather_tip}</blockquote>"
        "{switch_hint}"
    ),
    "digest_message_weather_home": (
        "☀️ <b>Доброе утро!</b>\n"
        "🏠 Домашний регион: <b>{district}</b>\n\n"
        "{weather_emoji} Погода сегодня: <b>{temp}°C</b> <i>({weather_desc})</i>\n"
        "<i>Мин {temp_min}°C / Макс {temp_max}°C</i>\n\n"
        "{emoji} Воздух: <b>{level}</b> · AQI: <b>{aqi}</b>\n\n"
        "<blockquote>💡 <b>Совет на день</b>\n"
        "{advice}\n{weather_tip}</blockquote>"
        "{switch_hint}"
    ),
    "digest_switch_hint": (
        "\n\n📍 <i>Чтобы посмотреть погоду в текущем регионе ({other_district}), нажмите кнопку ниже.</i>"
    ),
    "settings_title": (
        "🔔 <b>Уведомления и настройки</b>\n\n"
        "🚨 Опасный воздух: <b>{alert_state}</b>\n"
        "☀️ Утренняя сводка: <b>{digest_state}</b> <i>({digest_time})</i>\n"
        "🕒 Часовой пояс: <b>{tz}</b>\n"
        "🏠 Домашний регион: <b>{home}</b>\n\n"
        "<i>Нажмите кнопку ниже для изменения:</i>"
    ),
    "toggle_alert": "🚨 Опасный воздух: {state}",
    "toggle_digest": "☀️ Утренняя сводка: {state}",
    "toggle_time": "⏰ Время рассылки: {time}",
    "toggle_timezone": "🕒 Часовой пояс",
    "choose_timezone": "🕒 <b>Выберите часовой пояс</b>\n\nВ режиме «🌐 Автоматически» отображается местное время выбранного города.",
    "timezone_set": "✅ Часовой пояс: {tz}",
    "tz_auto": "🌐 Автоматически (время региона)",
    "tz_tashkent": "🇺🇿 Ташкент (UTC+5)",
    "tz_moscow": "🇷🇺 Москва (UTC+3)",
    "tz_tokyo": "🇯🇵 Токио (UTC+9)",
    "tz_dubai": "🇦🇪 Дубай (UTC+4)",
    "tz_almaty": "🇰🇿 Алматы (UTC+5)",
    "tz_istanbul": "🇹🇷 Стамбул (UTC+3)",
    "tz_london": "🇬🇧 Лондон (UTC+0)",
    "tz_new_york": "🇺🇸 Нью-Йорк (UTC-5)",
    "tz_utc": "⏱ UTC (+0)",
    "toggle_home": "🏠 Настроить домашний регион",
    "choose_digest_time": "⏰ Выберите время утренней сводки:",
    "digest_time_set": "✅ Время утренней сводки: {time}",
    "home_title": (
        "🏠 <b>Настройка домашнего региона</b>\n\n"
        "Даже если вы уедете в другой город или район, утренняя сводка и предупреждения "
        "об опасном воздухе будут приходить именно по этому домашнему региону.\n\n"
        "Текущий домашний регион: <b>{name}</b>"
    ),
    "btn_set_current_as_home": "🏠 Сделать текущий ({name}) домашним",
    "btn_clear_home": "❌ Сбросить домашний регион",
    "btn_back": "⬅️ Назад",
    "home_district_set": "✅ Домашний регион сохранен: <b>{name}</b>",
    "home_district_cleared": "Домашний регион сброшен.",
    "btn_switch_to_home": "🏠 {name} (Дом)",
    "btn_switch_to_other": "📍 {name} (Текущий)",
    "btn_all_districts": "🏙 Другие регионы",
    "my_district_info": (
        "📍 Текущий регион: <b>{current}</b>\n"
        "🏠 Домашний регион: <b>{home}</b>\n\n"
        "Чтобы изменить, отправьте геолокацию, найдите город или выберите из списка:"
    ),
    "btn_set_home_prompt": "🏠 Сделать этот район домашним",
    "state_on": "Включено ✅",
    "state_off": "Выключено ❌",
    # --- Обращение ---
    "cmp_limit": (
        "В сутки можно отправить не более {limit} обращений. Пожалуйста, попробуйте завтра."
    ),
    "cmp_choose_category": "📝 <b>Оставить обращение</b>\n🟢⚪️⚪️⚪️ <b>1/4</b> — Выберите тип обращения:",
    "cat_burning": "🔥 Сжигание мусора / листвы",
    "cat_industrial": "🏭 Промышленные выбросы",
    "cat_smoke_dust": "💨 Дым / пыль",
    "cat_transport": "🚗 Транспорт",
    "cat_tree_cutting": "🌳 Незаконная вырубка деревьев",
    "cat_other": "❓ Другое",
    "cmp_send_photo": "🟢🟢⚪️⚪️ <b>2/4</b> — Отправьте фото происшествия <i>(необязательно)</i>.",
    "cmp_photo_expected": "Пожалуйста, отправьте фото или нажмите «⏭ Пропустить».",
    "cmp_send_location": (
        "🟢🟢🟢⚪️ <b>3/4</b> — Отправьте место происшествия («📍 Отправить геолокацию»).\n"
        "<i>Если точное место неизвестно, можно использовать центр вашего района.</i>"
    ),
    "cmp_location_expected": "Пожалуйста, отправьте геолокацию кнопкой ниже.",
    "cmp_write_text": "🟢🟢🟢🟢 <b>4/4</b> — Кратко опишите ситуацию <i>(от 5 до 1000 символов)</i>:",
    "cmp_text_invalid": "Описание должно содержать от 5 до 1000 символов. Напишите ещё раз.",
    "cmp_confirm": (
        "📋 <b>Проверьте обращение</b>\n\n"
        "• <b>Тип:</b> {category}\n"
        "• <b>Район:</b> {district}\n"
        "• <b>Место:</b> {location}\n"
        "• <b>Фото:</b> {photo}\n\n"
        "<blockquote>{text}</blockquote>"
    ),
    "loc_exact": "точная точка",
    "loc_approx": "центр района (приблизительно)",
    "photo_yes": "есть",
    "photo_no": "нет",
    "cmp_saved": (
        "✅ Ваше обращение <b>№{id}</b> принято.\n"
        "<i>Мы уведомим вас в боте, когда статус изменится. Спасибо!</i>"
    ),
    "cmp_error": "При сохранении обращения произошла ошибка. Пожалуйста, попробуйте позже.",
    "cmp_session_expired": "Данные обращения не найдены. Пожалуйста, начните заново.",
    "status_new": "🆕 Новое",
    "status_in_progress": "⏳ В обработке",
    "status_resolved": "✅ Решено",
    "cmp_admin_note_line": "\n\n💬 <b>Комментарий:</b>\n{note}",
    "cmp_status_updated": (
        "📢 <b>Статус вашего обращения №{id} обновлён</b>\n"
        "Статус: <b>{status}</b>{note}"
    ),
}
