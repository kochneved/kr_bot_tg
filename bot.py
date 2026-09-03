import asyncio
import os
import uuid
import logging
import traceback
import glob
import aiofiles.os  # Используем для асинхронного удаления
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction
from aiogram.filters import CommandStart, Command
from aiogram.types import FSInputFile, Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.exceptions import TelegramBadRequest

# Импорт твоих модулей
from converter import process_video_to_circle, compress_video_to_size, normalize_video_compat
from database import init_db, add_or_update_user, count_total_users
from downloader import extract_video_url, download_video

# --- Настройки ---
load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")

if not BOT_TOKEN:
    raise ValueError("Не найден токен в файле .env!")
if not ADMIN_ID:
    logging.warning("TELEGRAM_ADMIN_ID не найден в .env, команда /stats и уведомления об ошибках не будут работать.")

# --- Конфигурация ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()
temp_dir = "temp"
os.makedirs(temp_dir, exist_ok=True)

# --- Константы ---
FILE_SIZE_LIMIT_MB = 20
FILE_SIZE_LIMIT_BYTES = FILE_SIZE_LIMIT_MB * 1024 * 1024
# Телеграм технически ограничивает видеосообщения (кружки) 60 секундами.
# Все, что длиннее, будет либо обрезано, либо отправлено как файл.
VIDEO_DURATION_LIMIT_SECONDS = 60
CONVERSION_TIMEOUT_SECONDS = 300  # 5 минут макс на обработку одного файла

# --- Мидлварь для регистрации пользователей ---
@dp.message.middleware()
async def user_logger_middleware(handler, event: Message, data):
    """
    Регистрирует пользователя. 
    ИСПРАВЛЕНИЕ: Обернуто в asyncio.to_thread, чтобы запись в БД не блокировала бота.
    """
    if event.from_user:
        await asyncio.to_thread(
            add_or_update_user,
            user_id=event.from_user.id,
            username=event.from_user.username,
            first_name=event.from_user.first_name
        )
    return await handler(event, data)

# --- Вспомогательные функции ---
async def clean_temp_at_startup():
    """Удаляет весь мусор из папки temp при запуске бота."""
    logging.info("🧹 Очистка временных файлов перед запуском...")
    files = glob.glob(os.path.join(temp_dir, "*"))
    count = 0
    for f in files:
        try:
            os.remove(f)
            count += 1
        except Exception as e:
            logging.error(f"Не удалось удалить файл {f}: {e}")
    logging.info(f"🧹 Очистка завершена. Удалено файлов: {count}")

async def safe_remove(path):
    """Асинхронно и безопасно удаляет файл."""
    if path and os.path.exists(path):
        try:
            await aiofiles.os.remove(path)
        except Exception as e:
            logging.error(f"Ошибка при удалении файла {path}: {e}")

# --- Обработчики ---

@dp.message(CommandStart())
async def send_welcome(message: Message):
    welcome_text = (
        "<b>Салют!</b>\n\n"
        "Я умею две вещи:\n"
        "1. <b>Делать кружки:</b> просто отправь мне видео или GIF (до 60 сек, до 20 МБ).\n"
        "2. <b>Скачивать видео:</b> отправь ссылку на TikTok, Shorts, Reels, VK.\n\n"
        "Просто отправь видео или ссылку, чтобы начать!"
    )
    await message.answer(welcome_text)

@dp.message(Command("stats"))
async def show_stats(message: Message):
    if str(message.from_user.id) != ADMIN_ID:
        return
    try:
        # БД тоже читаем в отдельном потоке, чтобы не тормозить
        total_users = await asyncio.to_thread(count_total_users)
        await message.answer(f"📊 Всего уникальных пользователей: <b>{total_users}</b>")
    except Exception as e:
        logging.error(f"Ошибка при получении статистики: {e}")
        await message.answer("Не удалось получить статистику.")

async def process_media_message(message: Message, file_id: str, file_size: int, duration: int):
    """
    Главная логика обработки медиа.
    Включает защиту от таймаутов и асинхронную очистку.
    """
    input_path = os.path.join(temp_dir, f"{uuid.uuid4()}.mp4")
    output_path = os.path.join(temp_dir, f"{uuid.uuid4()}_circle.mp4")

    try:
        # Проверки лимитов
        if file_size > FILE_SIZE_LIMIT_BYTES:
            await message.reply(f"❌ Файл слишком большой! Лимит {FILE_SIZE_LIMIT_MB} МБ.")
            return
        
        if duration > 0 and duration > VIDEO_DURATION_LIMIT_SECONDS:
            await message.reply(f"❌ Видео слишком длинное! Для кружочка нужно не более {VIDEO_DURATION_LIMIT_SECONDS} секунд.")
            return

        status_msg = await message.reply("Принял! Начинаю магию... 🧙‍♂️")
        await bot.send_chat_action(message.chat.id, ChatAction.RECORD_VIDEO_NOTE)
        
        # Скачивание
        await bot.download(file=file_id, destination=input_path)
        
        # Конвертация с таймаутом (ИСПРАВЛЕНИЕ: защита от зависания FFmpeg)
        try:
            success = await asyncio.wait_for(
                asyncio.to_thread(process_video_to_circle, input_path, output_path),
                timeout=CONVERSION_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            await status_msg.edit_text("⏳ Обработка заняла слишком много времени и была отменена.")
            logging.error(f"Timeout конвертации для пользователя {message.from_user.id}")
            return

        if success and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            try:
                await message.reply_video_note(FSInputFile(output_path))
                # Удаляем сообщение "Принял...", чтобы не засорять чат (опционально)
                await bot.delete_message(chat_id=message.chat.id, message_id=status_msg.message_id)
            except TelegramBadRequest as e:
                if "VOICE_MESSAGES_FORBIDDEN" in e.message:
                    await message.reply(
                        "Я не смог отправить кружок из-за твоих настроек приватности. 😟\n"
                        "Разреши голосовые сообщения в настройках Telegram."
                    )
                else:
                    raise e
        else:
            await status_msg.edit_text("Произошла ошибка при конвертации видео. 😟")
            if ADMIN_ID:
                await bot.send_message(ADMIN_ID, f"‼️ Ошибка конвертации (success=False)\nUser: {message.from_user.id}")

    except Exception as e:
        logging.error(f"Критическая ошибка: {e}", exc_info=True)
        await message.reply("Ой, что-то пошло не так. Администратор уведомлен. 🛠️")
        if ADMIN_ID:
            try:
                error_details = traceback.format_exc()
                await bot.send_message(
                    ADMIN_ID,
                    f"‼️ <b>CRASH REPORT</b>\nUser: {message.from_user.id}\nError: {e}\nTrace: {error_details[-500:]}"
                )
            except: pass

    finally:
        # ИСПРАВЛЕНИЕ: Асинхронное гарантированное удаление файлов
        await safe_remove(input_path)
        await safe_remove(output_path)

@dp.message(F.video)
async def handle_video(message: Message):
    if message.video_note:
        return
    await process_media_message(message, message.video.file_id, message.video.file_size, message.video.duration)

@dp.message(F.document)
async def handle_document(message: Message):
    if message.document.mime_type and ("video" in message.document.mime_type or "gif" in message.document.mime_type):
        duration = 0
        # Пытаемся вытащить длительность, если это видео-файл
        if hasattr(message.document, 'video') and message.document.video:
            duration = message.document.video.duration
        
        await process_media_message(message, message.document.file_id, message.document.file_size, duration)
    else:
        await message.reply("Это не похоже на видео или GIF файл.")

@dp.message(F.animation)
async def handle_animation(message: Message):
    await process_media_message(message, message.animation.file_id, message.animation.file_size, message.animation.duration)

async def safe_edit_status(msg: Message, text: str):
    """Безопасно обновляет статусное сообщение без падений."""
    try:
        await msg.edit_text(text)
    except Exception:
        pass

@dp.message(F.text)
async def handle_text_link(message: Message):
    """Обработка текстовых ссылок на TikTok, Shorts, Reels, VK с динамическим статусом."""
    url = extract_video_url(message.text)
    if not url:
        return

    status_msg = await message.reply("⏳ Скачиваю видео...")
    await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)

    download_res = await download_video(url, temp_dir=temp_dir)
    if not download_res.get('success'):
        err = download_res.get('error', 'Не удалось скачать видео.')
        await safe_edit_status(status_msg, f"❌ {err}")
        return

    filepath = download_res['filepath']
    title = download_res.get('title', 'Видео')
    duration = download_res.get('duration', 0)
    width = download_res.get('width')
    height = download_res.get('height')
    needs_transcode = download_res.get('needs_transcode', False)

    try:
        # Если видео требует сжатия (> 48 МБ) или нормализации для iOS (H.264)
        file_size = os.path.getsize(filepath)
        if file_size > 48 * 1024 * 1024 or needs_transcode:
            await safe_edit_status(status_msg, "⏳ Оптимизирую для Telegram...")
            await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)

            if file_size > 48 * 1024 * 1024:
                compressed_path = os.path.join(temp_dir, f"cmp_{uuid.uuid4()}.mp4")
                compressed_success = await asyncio.to_thread(compress_video_to_size, filepath, compressed_path, 45)
                if compressed_success and os.path.exists(compressed_path) and os.path.getsize(compressed_path) <= 50 * 1024 * 1024:
                    await safe_remove(filepath)
                    filepath = compressed_path
                else:
                    await safe_remove(compressed_path)
                    await safe_edit_status(status_msg, "❌ Видео слишком тяжелое и превышает лимит Telegram (50 МБ).")
                    return
            elif needs_transcode:
                compat_path = os.path.join(temp_dir, f"h264_{uuid.uuid4()}.mp4")
                compat_success = await asyncio.to_thread(normalize_video_compat, filepath, compat_path)
                if compat_success and os.path.exists(compat_path) and os.path.getsize(compat_path) > 0:
                    await safe_remove(filepath)
                    filepath = compat_path

        # Инлайн-кнопка для создания кружка в 1 клик
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(text="🔘 Сделать кружок", callback_data="make_circle")
            ]]
        )

        caption = f"🎬 <b>{title}</b>"
        if duration > 60:
            caption += f"\n<i>(Длительность: {duration} сек. Для кружка автоматически возьмутся первые 60 сек)</i>"

        await safe_edit_status(status_msg, "⏳ Отправляю видео...")
        await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)

        await message.reply_video(
            video=FSInputFile(filepath),
            caption=caption,
            duration=int(duration) if duration else None,
            width=int(width) if width else None,
            height=int(height) if height else None,
            supports_streaming=True,
            reply_markup=keyboard
        )
        await bot.delete_message(chat_id=message.chat.id, message_id=status_msg.message_id)

    except Exception as e:
        logging.error(f"Ошибка при обработке/отправке видео: {e}", exc_info=True)
        await safe_edit_status(status_msg, "❌ Произошла ошибка при отправке видео.")
    finally:
        await safe_remove(filepath)

@dp.callback_query(F.data == "make_circle")
async def handle_make_circle_callback(callback: CallbackQuery):
    """Превращает ранее отправленное ботом видео в кружок по нажатию кнопки."""
    msg = callback.message
    if not msg or not msg.video:
        await callback.answer("Видео не найдено", show_alert=True)
        return

    video = msg.video
    if video.file_size and video.file_size > FILE_SIZE_LIMIT_BYTES:
        await callback.answer(f"❌ Видео больше {FILE_SIZE_LIMIT_MB} МБ", show_alert=True)
        return

    await callback.answer("🧙‍♂️ Делаю кружок...")
    status_msg = await msg.reply("🧙‍♂️ Колдую над кружочком...")
    await bot.send_chat_action(msg.chat.id, ChatAction.RECORD_VIDEO_NOTE)

    input_path = os.path.join(temp_dir, f"{uuid.uuid4()}.mp4")
    output_path = os.path.join(temp_dir, f"{uuid.uuid4()}_circle.mp4")

    try:
        await bot.download(file=video.file_id, destination=input_path)

        success = await asyncio.wait_for(
            asyncio.to_thread(process_video_to_circle, input_path, output_path),
            timeout=CONVERSION_TIMEOUT_SECONDS
        )

        if success and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            try:
                await msg.reply_video_note(FSInputFile(output_path))
                await bot.delete_message(chat_id=msg.chat.id, message_id=status_msg.message_id)
            except TelegramBadRequest as e:
                if "VOICE_MESSAGES_FORBIDDEN" in e.message:
                    await status_msg.edit_text(
                        "Я не смог отправить кружок из-за настроек приватности. 😟\n"
                        "Разреши голосовые сообщения в настройках Telegram."
                    )
                else:
                    raise e
        else:
            await status_msg.edit_text("Ошибка при создании кружка 😟")
    except Exception as e:
        logging.error(f"Ошибка создания кружка по кнопке: {e}", exc_info=True)
        await status_msg.edit_text("Ой, что-то пошло не так при создании кружочка 🛠️")
    finally:
        await safe_remove(input_path)
        await safe_remove(output_path)

# --- Точка запуска ---
async def main():
    # Инициализация БД
    init_db()
    
    # Очистка мусора при старте
    await clean_temp_at_startup()
    
    logging.info("🚀 Бот запущен и готов к работе!")
    
    # Удаляем вебхук и запускаем поллинг
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("🛑 Бот остановлен вручную.")
