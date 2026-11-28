import asyncio
import datetime
import html
import os
import sqlite3
import speech_recognition as sr
from pydub import AudioSegment

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)

# ================= НАСТРОЙКИ =================
BOT_TOKEN = os.getenv("BOT_TOKEN")
YOUR_ID = 1145145409
ALINA_ID = 8419254331

ALLOWED_USERS = {YOUR_ID, ALINA_ID}
USER_NAMES = {YOUR_ID: "Макс", ALINA_ID: "Алина"}
DB_PATH = "home_organizer.db"
# =============================================

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


class Form(StatesGroup):
    add_shop = State()
    add_chore = State()
    add_bill = State()


# --- БАЗА ДАННЫХ ---
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,      -- 'shop' или 'chore'
                text TEXT,
                done INTEGER DEFAULT 0,
                added_by TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                amount TEXT,
                day INTEGER         -- день месяца (1-31)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS active_messages (
                user_id INTEGER,
                category TEXT,      -- 'shop', 'chore' или 'bill'
                message_id INTEGER,
                PRIMARY KEY (user_id, category)
            )
        """)


def save_active_message(user_id: int, category: str, message_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO active_messages (user_id, category, message_id) VALUES (?, ?, ?)",
            (user_id, category, message_id)
        )


# --- СИНХРОНИЗАЦИЯ В РЕАЛЬНОМ ВРЕМЕНИ ---
async def sync_lists(category: str):
    kb = build_bills_kb() if category == "bill" else build_list_kb(category)
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT user_id, message_id FROM active_messages WHERE category = ?",
            (category,)
        ).fetchall()

    for uid, msg_id in rows:
        try:
            await bot.edit_message_reply_markup(
                chat_id=uid,
                message_id=msg_id,
                reply_markup=kb
            )
        except Exception:
            pass


# --- КЛАВИАТУРЫ ---
main_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🛒 Покупки"), KeyboardButton(text="🧹 Дела")],
        [KeyboardButton(text="💸 Платежи")]
    ],
    resize_keyboard=True
)


def build_list_kb(category: str):
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, text, done, added_by FROM items WHERE category = ? ORDER BY done ASC, id DESC",
            (category,)
        ).fetchall()

    buttons = []
    for item_id, text, done, added_by in rows:
        status = "✅" if done else "⬜"
        author_tag = f" ({added_by})" if added_by else ""
        buttons.append([
            InlineKeyboardButton(
                text=f"{status} {text}{author_tag}",
                callback_data=f"toggle:{category}:{item_id}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="➕ Добавить", callback_data=f"add:{category}"),
        InlineKeyboardButton(text="🗑 Очистить готовое", callback_data=f"clear:{category}")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_bills_kb():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT id, title, amount, day FROM bills ORDER BY day ASC").fetchall()

    buttons = []
    for bill_id, title, amount, day in rows:
        buttons.append([
            InlineKeyboardButton(
                text=f"📅 {day}-е число · {title} — {amount}",
                callback_data=f"del_bill:{bill_id}"
            )
        ])
    buttons.append([InlineKeyboardButton(text="➕ Добавить платеж", callback_data="add:bill")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def is_allowed(user_id: int) -> bool:
    return user_id in ALLOWED_USERS


# --- ХЭНДЛЕРЫ ---
@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    if not is_allowed(message.from_user.id):
        return await message.answer("🔒 Это личный домашний бот. Доступ закрыт.")

    name = USER_NAMES.get(message.from_user.id, "привет")
    welcome_text = (
        f"🏡 <b>Привет, {name}!</b>\n"
        f"Это наш общий домашний органайзер.\n\n"
        f"• <b>🛒 Покупки</b> — общий список в магазин\n"
        f"• <b>🧹 Дела</b> — домашние задачи\n"
        f"• <b>💸 Платежи</b> — регулярные счета и напоминания\n\n"
        f"<blockquote>🎙 <b>Голосовой ввод:</b> просто запиши голосовое, и товары сами попадут в покупки. "
        f"Если начать со слова <i>«дело»</i> — задача улетит в домашние дела.</blockquote>"
    )
    await message.answer(welcome_text, reply_markup=main_kb, parse_mode="HTML")


@dp.message(F.text == "🛒 Покупки")
async def show_shop(message: types.Message, state: FSMContext):
    if not is_allowed(message.from_user.id):
        return
    await state.clear()
    text = (
        "🛒 <b>Список покупок</b>\n"
        "<i>Нажми на пункт, чтобы вычеркнуть — обновится у обоих сразу.</i>"
    )
    sent = await message.answer(text, reply_markup=build_list_kb("shop"), parse_mode="HTML")
    save_active_message(message.from_user.id, "shop", sent.message_id)


@dp.message(F.text == "🧹 Дела")
async def show_chores(message: types.Message, state: FSMContext):
    if not is_allowed(message.from_user.id):
        return
    await state.clear()
    text = (
        "🧹 <b>Домашние дела</b>\n"
        "<i>Отмечай выполненное — список синхронизируется в реальном времени.</i>"
    )
    sent = await message.answer(text, reply_markup=build_list_kb("chore"), parse_mode="HTML")
    save_active_message(message.from_user.id, "chore", sent.message_id)


@dp.message(F.text == "💸 Платежи")
async def show_bills(message: types.Message, state: FSMContext):
    if not is_allowed(message.from_user.id):
        return
    await state.clear()
    text = (
        "💸 <b>Регулярные платежи</b>\n"
        "<i>Напомню обоим в 10:00 в день оплаты. Нажми на платеж, чтобы удалить его.</i>"
    )
    sent = await message.answer(text, reply_markup=build_bills_kb(), parse_mode="HTML")
    save_active_message(message.from_user.id, "bill", sent.message_id)


# --- КНОПКИ СПИСКОВ ---
@dp.callback_query(F.data.startswith("toggle:"))
async def toggle_item(callback: types.CallbackQuery):
    _, category, item_id = callback.data.split(":")
    save_active_message(callback.from_user.id, category, callback.message.message_id)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE items SET done = 1 - done WHERE id = ?", (item_id,))
    await sync_lists(category)
    await callback.answer()


@dp.callback_query(F.data.startswith("clear:"))
async def clear_done(callback: types.CallbackQuery):
    _, category = callback.data.split(":")
    save_active_message(callback.from_user.id, category, callback.message.message_id)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM items WHERE category = ? AND done = 1", (category,))
    await sync_lists(category)
    await callback.answer("✨ Выполненные пункты убраны")


@dp.callback_query(F.data.startswith("add:"))
async def start_add(callback: types.CallbackQuery, state: FSMContext):
    _, category = callback.data.split(":")
    if category == "shop":
        await state.set_state(Form.add_shop)
        await callback.message.answer(
            "🛒 <b>Что добавить в покупки?</b>\n<i>Можно написать несколько товаров через запятую.</i>",
            parse_mode="HTML"
        )
    elif category == "chore":
        await state.set_state(Form.add_chore)
        await callback.message.answer(
            "🧹 <b>Какое дело добавить?</b>\n<i>Напиши задачу одним сообщением.</i>",
            parse_mode="HTML"
        )
    elif category == "bill":
        await state.set_state(Form.add_bill)
        await callback.message.answer(
            "💸 <b>Новый регулярный платеж</b>\n"
            "Введи в формате: <code>Название | Сумма | День месяца</code>\n\n"
            "<i>Пример:</i> <code>Интернет | 700₽ | 25</code>",
            parse_mode="HTML"
        )
    await callback.answer()


@dp.callback_query(F.data.startswith("del_bill:"))
async def delete_bill(callback: types.CallbackQuery):
    _, bill_id = callback.data.split(":")
    save_active_message(callback.from_user.id, "bill", callback.message.message_id)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
    await sync_lists("bill")
    await callback.answer("🗑 Платеж удален")


# --- СОХРАНЕНИЕ ТЕКСТА ---
@dp.message(Form.add_shop)
async def save_shop(message: types.Message, state: FSMContext):
    items = [x.strip().capitalize() for x in message.text.split(",") if x.strip()]
    author = USER_NAMES.get(message.from_user.id, "")
    with sqlite3.connect(DB_PATH) as conn:
        for item in items:
            conn.execute("INSERT INTO items (category, text, added_by) VALUES ('shop', ?, ?)", (item, author))
    await state.clear()
    added_str = html.escape(", ".join(items))
    sent = await message.answer(
        f"✅ Добавлено в покупки: <b>{added_str}</b>",
        reply_markup=build_list_kb("shop"),
        parse_mode="HTML"
    )
    save_active_message(message.from_user.id, "shop", sent.message_id)
    await sync_lists("shop")


@dp.message(Form.add_chore)
async def save_chore(message: types.Message, state: FSMContext):
    chore_text = message.text.strip().capitalize()
    author = USER_NAMES.get(message.from_user.id, "")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO items (category, text, added_by) VALUES ('chore', ?, ?)",
                     (chore_text, author))
    await state.clear()
    sent = await message.answer(
        f"✅ Добавлено в дела: <b>{html.escape(chore_text)}</b>",
        reply_markup=build_list_kb("chore"),
        parse_mode="HTML"
    )
    save_active_message(message.from_user.id, "chore", sent.message_id)
    await sync_lists("chore")


@dp.message(Form.add_bill)
async def save_bill(message: types.Message, state: FSMContext):
    try:
        title, amount, day = [x.strip() for x in message.text.split("|")]
        day_int = int(day)
        if not (1 <= day_int <= 31):
            raise ValueError
    except ValueError:
        return await message.answer(
            "⚠️ Неверный формат. Попробуй так:\n<code>Интернет | 700₽ | 25</code>",
            parse_mode="HTML"
        )

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO bills (title, amount, day) VALUES (?, ?, ?)", (title, amount, day_int))
    await state.clear()
    sent = await message.answer(
        f"✅ Платеж сохранен: <b>{html.escape(title)}</b> ({html.escape(amount)}, {day_int}-го числа)",
        reply_markup=build_bills_kb(),
        parse_mode="HTML"
    )
    save_active_message(message.from_user.id, "bill", sent.message_id)
    await sync_lists("bill")


# --- ГОЛОСОВОЙ ВВОД ---
@dp.message(F.voice)
async def handle_voice(message: types.Message):
    if not is_allowed(message.from_user.id):
        return

    ogg_path = f"voice_{message.message_id}.ogg"
    wav_path = f"voice_{message.message_id}.wav"

    try:
        file = await bot.get_file(message.voice.file_id)
        await bot.download_file(file.file_path, ogg_path)

        AudioSegment.from_ogg(ogg_path).export(wav_path, format="wav")

        recognizer = sr.Recognizer()
        with sr.AudioFile(wav_path) as source:
            audio_data = recognizer.record(source)
            text = recognizer.recognize_google(audio_data, language="ru-RU")

        lower_text = text.lower()
        author = USER_NAMES.get(message.from_user.id, "")

        if lower_text.startswith("дело "):
            clean_text = text[5:].strip().capitalize()
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute("INSERT INTO items (category, text, added_by) VALUES ('chore', ?, ?)",
                             (clean_text, author))
            sent = await message.answer(
                f"🎙 Добавлено в дела: <b>{html.escape(clean_text)}</b>",
                reply_markup=build_list_kb("chore"),
                parse_mode="HTML"
            )
            save_active_message(message.from_user.id, "chore", sent.message_id)
            await sync_lists("chore")
        else:
            raw_items = text.replace(" и ", ",").split(",")
            items = [x.strip().capitalize() for x in raw_items if x.strip()]
            with sqlite3.connect(DB_PATH) as conn:
                for item in items:
                    conn.execute("INSERT INTO items (category, text, added_by) VALUES ('shop', ?, ?)",
                                 (item, author))
            added_str = html.escape(", ".join(items))
            sent = await message.answer(
                f"🎙 Добавлено в покупки: <b>{added_str}</b>",
                reply_markup=build_list_kb("shop"),
                parse_mode="HTML"
            )
            save_active_message(message.from_user.id, "shop", sent.message_id)
            await sync_lists("shop")

    except sr.UnknownValueError:
        await message.answer("🤔 Не удалось разобрать речь — попробуй сказать чуть четче.")
    except Exception as e:
        await message.answer(f"⚠️ Ошибка обработки голоса: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        for path in (ogg_path, wav_path):
            if os.path.exists(path):
                os.remove(path)


# --- ФОНОВЫЕ НАПОМИНАНИЯ О ПЛАТЕЖАХ ---
async def bills_reminder_loop():
    sent_today = None
    while True:
        now = datetime.datetime.now()
        if now.hour == 10 and sent_today != now.date():
            with sqlite3.connect(DB_PATH) as conn:
                bills = conn.execute("SELECT title, amount FROM bills WHERE day = ?", (now.day,)).fetchall()
            if bills:
                lines = "\n".join([f"• <b>{html.escape(title)}</b> — {html.escape(amount)}" for title, amount in bills])
                text = f"⏰ <b>Напоминание о платежах на сегодня:</b>\n\n{lines}"
                for uid in ALLOWED_USERS:
                    try:
                        await bot.send_message(uid, text, parse_mode="HTML")
                    except Exception:
                        pass
            sent_today = now.date()
        await asyncio.sleep(60)


async def main():
    init_db()
    asyncio.create_task(bills_reminder_loop())
    print("Бот запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
