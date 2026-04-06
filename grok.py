import asyncio
import sqlite3
import os
import time
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError, RPCError

# --- НАСТРОЙКИ ---
API_TOKEN = '8648072212:AAE-hC9VtVpHpAgdY3tgj8GNNEucu1QfRXc'
API_ID = 20652575  # Ваш API ID
API_HASH = 'c0d5c94ec3c668444dca9525940d876d'

bot = Bot(token=API_TOKEN)
dp = Dispatcher()

# База данных с таймаутом
db = sqlite3.connect('bot_data.db', check_same_thread=False, timeout=20)
cur = db.cursor()


def init_db():
    cur.execute('''CREATE TABLE IF NOT EXISTS accounts 
                   (phone TEXT PRIMARY KEY, owner_id INTEGER, expires INTEGER, 
                    text TEXT DEFAULT 'Привет!', photo_id TEXT, 
                    interval INTEGER DEFAULT 5, chats TEXT DEFAULT '',
                    is_running INTEGER DEFAULT 0)''')
    db.commit()


init_db()


class States(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_password = State()
    waiting_for_rent_time = State()
    edit_text = State()
    edit_interval = State()
    edit_chats = State()
    add_photo = State()


# --- КНОПКИ ---
def main_menu():
    kb = ReplyKeyboardBuilder()
    kb.button(text="📂 Каталог аккаунтов")
    kb.button(text="🔑 Моя аренда")
    return kb.as_markup(resize_keyboard=True)


@dp.message(Command("start"))
async def start_cmd(message: types.Message):
    await message.answer("🤖 Бот запущен. Все ошибки исправлены.", reply_markup=main_menu())


# --- ДОБАВЛЕНИЕ ---
@dp.message(Command("addacc"))
async def add_acc_start(message: types.Message, state: FSMContext):
    await message.answer("Введите номер телефона (+7...):")
    await state.set_state(States.waiting_for_phone)


@dp.message(States.waiting_for_phone)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip().replace(" ", "")
    client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
    await client.connect()
    try:
        sent_code = await client.send_code_request(phone)
        await state.update_data(phone=phone, hash=sent_code.phone_code_hash)
        await message.answer(f"📩 Код отправлен. Введите его:")
        await state.set_state(States.waiting_for_code)
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(States.waiting_for_code)
async def process_code(message: types.Message, state: FSMContext):
    data = await state.get_data()
    phone, code = data['phone'], message.text.strip()
    client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
    await client.connect()
    try:
        await client.sign_in(phone, code, phone_code_hash=data['hash'])
        cur.execute('INSERT OR REPLACE INTO accounts (phone, owner_id, expires, is_running) VALUES (?, NULL, 0, 0)',
                    (phone,))
        db.commit()
        await message.answer(f"✅ Аккаунт {phone} добавлен!")
        await state.clear()
    except SessionPasswordNeededError:
        await message.answer("🔐 Введите пароль 2FA:")
        await state.set_state(States.waiting_for_password)
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
    finally:
        await client.disconnect()


@dp.message(States.waiting_for_password)
async def process_password(message: types.Message, state: FSMContext):
    data = await state.get_data()
    phone, password = data['phone'], message.text.strip()
    client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
    await client.connect()
    try:
        await client.sign_in(password=password)
        cur.execute('INSERT OR REPLACE INTO accounts (phone, owner_id, expires, is_running) VALUES (?, NULL, 0, 0)',
                    (phone,))
        db.commit()
        await message.answer(f"✅ Аккаунт {phone} добавлен!")
        await state.clear()
    except Exception as e:
        await message.answer(f"❌ Ошибка 2FA: {e}")
    finally:
        await client.disconnect()


# --- КАТАЛОГ ---
@dp.message(F.text == "📂 Каталог аккаунтов")
async def show_catalog(message: types.Message):
    now = int(time.time())
    cur.execute('SELECT phone FROM accounts WHERE owner_id IS NULL OR expires < ?', (now,))
    free_accs = cur.fetchall()
    if not free_accs: return await message.answer("📭 Нет свободных аккаунтов.")
    kb = InlineKeyboardBuilder()
    for (phone,) in free_accs:
        kb.button(text=f"📱 {phone}", callback_data=f"rent_init_{phone}")
    kb.adjust(2)
    await message.answer("Выберите аккаунт:", reply_markup=kb.as_markup())


@dp.callback_query(F.data.startswith("rent_init_"))
async def rent_input_time(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(rent_phone=call.data.replace("rent_init_", ""))
    await call.message.answer("Введите время аренды (30-600 мин):")
    await state.set_state(States.waiting_for_rent_time)


@dp.message(States.waiting_for_rent_time)
async def process_rent_finish(message: types.Message, state: FSMContext):
    if not message.text.isdigit(): return
    mins = int(message.text)
    data = await state.get_data()
    expires = int(time.time()) + (mins * 60)
    cur.execute('UPDATE accounts SET owner_id = ?, expires = ?, is_running = 0 WHERE phone = ?',
                (message.from_user.id, expires, data['rent_phone']))
    db.commit()
    await message.answer(f"✅ Арендовано на {mins} мин!", reply_markup=main_menu())
    await state.clear()


# --- УПРАВЛЕНИЕ ---
@dp.message(F.text == "🔑 Моя аренда")
async def my_rent(message: types.Message):
    now = int(time.time())
    cur.execute('SELECT phone, expires FROM accounts WHERE owner_id = ? AND expires > ?', (message.from_user.id, now))
    rented = cur.fetchall()
    if not rented: return await message.answer("Активных аренд нет.")
    kb = InlineKeyboardBuilder()
    for phone, exp in rented:
        kb.button(text=f"⚙️ {phone}", callback_data=f"manage_{phone}")
    kb.adjust(1)
    await message.answer("Ваши аккаунты:", reply_markup=kb.as_markup())


@dp.callback_query(F.data.startswith("manage_"))
async def manage_acc(call: types.CallbackQuery):
    phone = call.data.replace("manage_", "")
    cur.execute('SELECT text, photo_id, interval, chats, is_running FROM accounts WHERE phone = ?', (phone,))
    res = cur.fetchone()

    if not res:
        # ИСПРАВЛЕНИЕ ОШИБКИ: Не пытаемся редактировать текст с помощью ReplyKeyboardMarkup
        return await call.message.answer("Ошибка: аккаунт не найден.", reply_markup=main_menu())

    text, photo, interval, chats, is_running = res
    status = "🟢 ЗАПУЩЕНА" if is_running else "⚪️ ОСТАНОВЛЕНА"
    photo_status = "✅ Есть" if photo else "❌ Нет"

    msg = (f"🛠 **Настройки {phone}**\nСтатус: {status}\n\n"
           f"📝 Текст: {text}\n"
           f"🖼 Фото: {photo_status}\n"
           f"⏱ Интервал: {interval} сек\n"
           f"👥 Чаты: {chats if chats else 'Пусто'}")

    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Текст", callback_data=f"edit_text_{phone}")
    kb.button(text="⏱ Инт.", callback_data=f"edit_int_{phone}")
    kb.button(text="👥 Чаты", callback_data=f"edit_chats_{phone}")
    kb.button(text="🖼 Фото", callback_data=f"edit_photo_{phone}")

    btn_run = "🛑 ОСТАНОВИТЬ" if is_running else "🚀 ЗАПУСК"
    kb.button(text=btn_run, callback_data=f"{'stop' if is_running else 'run'}_{phone}")

    kb.adjust(2)
    try:
        await call.message.edit_text(msg, reply_markup=kb.as_markup(), parse_mode="Markdown")
    except Exception:
        await call.message.answer(msg, reply_markup=kb.as_markup(), parse_mode="Markdown")


# --- РЕДАКТИРОВАНИЕ ---
@dp.callback_query(F.data.startswith("edit_int_"))
async def edit_int_start(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_phone=call.data.replace("edit_int_", ""))
    await call.message.answer("Введите интервал в секундах:")
    await state.set_state(States.edit_interval)


@dp.message(States.edit_interval)
async def edit_int_finish(message: types.Message, state: FSMContext):
    if not message.text.isdigit(): return
    data = await state.get_data()
    cur.execute('UPDATE accounts SET interval = ? WHERE phone = ?', (int(message.text), data['target_phone']))
    db.commit()
    await message.answer("✅ Интервал обновлен.")
    await state.clear()


@dp.callback_query(F.data.startswith("edit_text_"))
async def edit_text_start(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_phone=call.data.replace("edit_text_", ""))
    await call.message.answer("Введите новый текст:")
    await state.set_state(States.edit_text)


@dp.message(States.edit_text)
async def edit_text_finish(message: types.Message, state: FSMContext):
    data = await state.get_data()
    cur.execute('UPDATE accounts SET text = ? WHERE phone = ?', (message.text, data['target_phone']))
    db.commit()
    await message.answer("✅ Текст обновлен.")
    await state.clear()


@dp.callback_query(F.data.startswith("edit_chats_"))
async def edit_chats_start(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_phone=call.data.replace("edit_chats_", ""))
    await call.message.answer("Введите чаты через запятую:")
    await state.set_state(States.edit_chats)


@dp.message(States.edit_chats)
async def edit_chats_finish(message: types.Message, state: FSMContext):
    data = await state.get_data()
    cur.execute('UPDATE accounts SET chats = ? WHERE phone = ?', (message.text, data['target_phone']))
    db.commit()
    await message.answer("✅ Чаты обновлены.")
    await state.clear()


@dp.callback_query(F.data.startswith("edit_photo_"))
async def edit_photo_start(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(target_phone=call.data.replace("edit_photo_", ""))
    await call.message.answer("Отправьте фото:")
    await state.set_state(States.add_photo)


@dp.message(States.add_photo, F.photo)
async def add_photo_finish(message: types.Message, state: FSMContext):
    data = await state.get_data()
    photo_id = message.photo[-1].file_id
    cur.execute('UPDATE accounts SET photo_id = ? WHERE phone = ?', (photo_id, data['target_phone']))
    db.commit()
    await message.answer("✅ Фото сохранено.")
    await state.clear()


# --- ЛОГИКА РАССЫЛКИ ---
async def broadcast_loop(phone, user_id):
    client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
    try:
        await client.connect()
        while True:
            # Читаем актуальные данные из БД на каждом цикле
            cur.execute(
                'SELECT is_running, owner_id, expires, text, photo_id, interval, chats FROM accounts WHERE phone = ?',
                (phone,))
            res = cur.fetchone()
            if not res or res[0] == 0: break

            is_run, owner, expires, text, photo_id, interval, chats_str = res
            if int(time.time()) > expires:
                cur.execute('UPDATE accounts SET is_running = 0, owner_id = NULL WHERE phone = ?', (phone,))
                db.commit()
                await bot.send_message(user_id, f"⏰ Аренда {phone} истекла.")
                break

            chats = [c.strip() for c in chats_str.split(',') if c.strip()]
            if not chats:
                await bot.send_message(user_id, f"⚠️ На {phone} нет чатов для рассылки. Остановлено.")
                cur.execute('UPDATE accounts SET is_running = 0 WHERE phone = ?', (phone,))
                db.commit()
                break

            for chat in chats:
                # Вторичная проверка флага перед каждой отправкой
                cur.execute('SELECT is_running FROM accounts WHERE phone = ?', (phone,))
                r = cur.fetchone()
                if not r or r[0] == 0: break

                try:
                    if photo_id:
                        file = await bot.get_file(photo_id)
                        path = f"temp_{phone}.jpg"
                        await bot.download_file(file.file_path, path)
                        await client.send_file(chat, path, caption=text)
                        if os.path.exists(path): os.remove(path)
                    else:
                        await client.send_message(chat, text)
                except RPCError:
                    pass  # Пропускаем ошибки прав в чате
                except Exception as e:
                    print(f"Ошибка на {phone} в чате {chat}: {e}")

                await asyncio.sleep(interval)

            await asyncio.sleep(2)  # Пауза перед новым кругом
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("run_"))
async def run_cmd(call: types.CallbackQuery):
    phone = call.data.replace("run_", "")
    cur.execute('UPDATE accounts SET is_running = 1 WHERE phone = ?', (phone,))
    db.commit()
    asyncio.create_task(broadcast_loop(phone, call.from_user.id))
    await call.answer("🚀 Рассылка запущена!")
    await manage_acc(call)


@dp.callback_query(F.data.startswith("stop_"))
async def stop_cmd(call: types.CallbackQuery):
    phone = call.data.replace("stop_", "")
    cur.execute('UPDATE accounts SET is_running = 0 WHERE phone = ?', (phone,))
    db.commit()
    await call.answer("🛑 Рассылка остановлена!")
    await manage_acc(call)


async def main():
    if not os.path.exists('sessions'): os.makedirs('sessions')
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())