from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Iterable, List, Tuple

import telebot
from telebot import apihelper
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8559307072:AAGHxgO9dOBq5sK8mLdgGhcdAxlljmtwfFI")
BASE_DIR = Path(__file__).resolve().parent
BASEDISK_DIR = Path(os.getenv("BASEDISK_PATH", BASE_DIR))
PROTECTED_NAMES = {
    "app.py",
    "bot.py",
    "requirements.txt",
    "run.ps1",
    "run.sh",
    "run.bat",
}

# Telegram API timeouts can be too strict for big files.
apihelper.CONNECT_TIMEOUT = 30
apihelper.READ_TIMEOUT = 120
apihelper.RETRY_ON_ERROR = True

MAX_FILE_MB = 200
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
ESTIMATED_MBPS = 2.5

bot = telebot.TeleBot(TOKEN, parse_mode="HTML")


def ensure_basedisk() -> None:
    BASEDISK_DIR.mkdir(parents=True, exist_ok=True)


def format_bytes(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024:
            return f"{num:.2f} {unit}" if unit != "B" else f"{num} {unit}"
        num /= 1024
    return f"{num:.2f} PB"


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    return f"{minutes:02d}:{secs:02d}"


def estimate_seconds(size_bytes: int | None) -> int:
    if not size_bytes:
        return 0
    return int((size_bytes / (1024 * 1024)) / ESTIMATED_MBPS)


def start_status_updater(chat_id: int, message_id: int, label: str, estimate: int) -> threading.Event:
    stop_event = threading.Event()

    def _run() -> None:
        started = time.time()
        while not stop_event.is_set():
            elapsed = int(time.time() - started)
            remaining = max(0, estimate - elapsed)
            if estimate > 0:
                text = (
                    f"⏳ <b>{label}</b>\n"
                    f"Прошло: <b>{format_duration(elapsed)}</b>\n"
                    f"Осталось: <b>{format_duration(remaining)}</b>"
                )
            else:
                text = f"⏳ <b>{label}</b>\nПрошло: <b>{format_duration(elapsed)}</b>"
            try:
                bot.edit_message_text(text, chat_id, message_id)
            except Exception:
                pass
            stop_event.wait(2)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return stop_event

def disk_stats() -> Tuple[int, int, int]:
    usage = shutil.disk_usage(BASEDISK_DIR)
    return usage.total, usage.used, usage.free


def clean_filename(name: str) -> str:
    name = name.strip()
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name)
    return name or "file"


def list_files() -> List[Path]:
    ensure_basedisk()
    files = [
        path
        for path in BASEDISK_DIR.iterdir()
        if path.is_file()
        and not path.name.startswith(".")
        and path.name not in PROTECTED_NAMES
    ]
    return sorted(files, key=lambda p: p.name.lower())


def files_page(files: List[Path], page: int, per_page: int = 20) -> Tuple[List[Path], int]:
    total_pages = max(1, (len(files) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    start = page * per_page
    end = start + per_page
    return files[start:end], total_pages


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("📥 Загрузить", callback_data="upload_help"),
        InlineKeyboardButton("📂 Список файлов", callback_data="list:0"),
        InlineKeyboardButton("💾 Память", callback_data="storage"),
        InlineKeyboardButton("🧹 Очистить", callback_data="clear_confirm"),
        InlineKeyboardButton("🔄 Обновить", callback_data="refresh"),
        InlineKeyboardButton("ℹ️ О проекте", callback_data="about"),
    )
    return kb


def files_keyboard(files: Iterable[Path], page: int, total_pages: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    for path in files:
        label = f"📄 {path.name}"
        cb = f"file:{path.relative_to(BASEDISK_DIR)}"
        kb.add(InlineKeyboardButton(label[:60], callback_data=cb))

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"list:{page - 1}"))
    nav.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"list:{page + 1}"))
    kb.row(*nav)
    kb.add(InlineKeyboardButton("🏠 Меню", callback_data="menu"))
    return kb


def file_actions_keyboard(rel_path: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("⬇️ Скачать", callback_data=f"download:{rel_path}"),
        InlineKeyboardButton("🗑 Удалить", callback_data=f"delete:{rel_path}"),
        InlineKeyboardButton("📂 Назад", callback_data="list:0"),
        InlineKeyboardButton("🏠 Меню", callback_data="menu"),
    )
    return kb


@bot.message_handler(commands=["start", "menu"])
def start(message: Message) -> None:
    ensure_basedisk()
    bot.send_message(
        message.chat.id,
        "<b>Basedisk Bot</b>\n"
        "Сохраняю файлы в корень проекта (без подпапок).\n"
        "Отправьте файл или используйте меню ниже.",
        reply_markup=main_menu(),
    )


@bot.message_handler(content_types=[
    "document",
    "photo",
    "video",
    "audio",
    "voice",
    "video_note",
])
def handle_file(message: Message) -> None:
    ensure_basedisk()

    if message.document:
        file_id = message.document.file_id
        filename = message.document.file_name or "document"
        size = message.document.file_size
    elif message.photo:
        file_id = message.photo[-1].file_id
        filename = f"photo_{file_id}.jpg"
        size = message.photo[-1].file_size
    elif message.video:
        file_id = message.video.file_id
        filename = message.video.file_name or f"video_{file_id}.mp4"
        size = message.video.file_size
    elif message.audio:
        file_id = message.audio.file_id
        filename = message.audio.file_name or f"audio_{file_id}.mp3"
        size = message.audio.file_size
    elif message.voice:
        file_id = message.voice.file_id
        filename = f"voice_{file_id}.ogg"
        size = message.voice.file_size
    else:
        file_id = message.video_note.file_id
        filename = f"video_note_{file_id}.mp4"
        size = message.video_note.file_size

    if size and size > MAX_FILE_BYTES:
        bot.reply_to(
            message,
            f"⚠️ Файл слишком большой: <b>{format_bytes(size)}</b>\n"
            f"Максимум: <b>{MAX_FILE_MB} MB</b>.",
            reply_markup=main_menu(),
        )
        return

    filename = clean_filename(filename)
    if filename in PROTECTED_NAMES or filename.startswith("."):
        bot.reply_to(
            message,
            "⚠️ Это имя зарезервировано. Переименуйте файл.",
            reply_markup=main_menu(),
        )
        return
    save_path = BASEDISK_DIR / filename

    estimate = estimate_seconds(size)
    status_message = bot.reply_to(
        message,
        "⏳ <b>Скачиваю файл</b>\nПрошло: <b>00:00</b>",
    )
    stop_event = start_status_updater(
        status_message.chat.id,
        status_message.message_id,
        "Скачиваю файл",
        estimate,
    )

    try:
        tg_file = bot.get_file(file_id)
        data = bot.download_file(tg_file.file_path)
        save_path.write_bytes(data)
    finally:
        stop_event.set()

    total, used, free = disk_stats()
    bot.edit_message_text(
        "✅ <b>Файл сохранен</b>\n"
        f"Имя: <code>{save_path.name}</code>\n"
        f"Размер: <b>{format_bytes(save_path.stat().st_size)}</b>\n"
        f"Свободно на диске: <b>{format_bytes(free)}</b>",
        status_message.chat.id,
        status_message.message_id,
        reply_markup=main_menu(),
    )


@bot.callback_query_handler(func=lambda call: True)
def handle_callback(call) -> None:
    ensure_basedisk()
    data = call.data or ""

    if data == "menu":
        bot.edit_message_text(
            "<b>Basedisk Bot</b>\nВыберите действие:",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data == "refresh":
        bot.edit_message_text(
            "<b>Basedisk Bot</b>\nОбновлено. Выберите действие:",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data == "about":
        bot.edit_message_text(
            "<b>Basedisk Bot</b>\n"
            "Локальный мини-диск внутри проекта.\n"
            "Работает с любыми файлами из Telegram.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data == "upload_help":
        bot.edit_message_text(
            "📥 <b>Загрузка</b>\n"
            "Просто отправьте файл в чат - я сохраню его в корне проекта.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data == "storage":
        total, used, free = disk_stats()
        bot.edit_message_text(
            "💾 <b>Память диска</b>\n"
            f"Всего: <b>{format_bytes(total)}</b>\n"
            f"Занято: <b>{format_bytes(used)}</b>\n"
            f"Свободно: <b>{format_bytes(free)}</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data == "clear_confirm":
        kb = InlineKeyboardMarkup()
        kb.add(
            InlineKeyboardButton("⚠️ Да, очистить", callback_data="clear"),
            InlineKeyboardButton("⬅️ Назад", callback_data="menu"),
        )
        bot.edit_message_text(
            "🧹 <b>Очистка</b>\nУдалить все файлы?",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=kb,
        )
        return

    if data == "clear":
        removed = 0
        for path in list_files():
            if path.is_file():
                path.unlink()
                removed += 1
        bot.edit_message_text(
            f"✅ Удалено файлов: <b>{removed}</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data.startswith("list:"):
        page = int(data.split(":", 1)[1])
        files = list_files()
        page_files, total_pages = files_page(files, page)
        if not files:
            bot.edit_message_text(
                "📂 <b>Список файлов пуст</b>",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=main_menu(),
            )
            return
        bot.edit_message_text(
            "📂 <b>Список файлов</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=files_keyboard(page_files, page, total_pages),
        )
        return

    if data.startswith("file:"):
        rel = data.split(":", 1)[1]
        path = BASEDISK_DIR / rel
        if not path.exists():
            bot.answer_callback_query(call.id, "Файл не найден")
            return
        if path.name in PROTECTED_NAMES or path.name.startswith("."):
            bot.answer_callback_query(call.id, "Файл недоступен")
            return
        size = format_bytes(path.stat().st_size)
        bot.edit_message_text(
            "📄 <b>Файл</b>\n"
            f"Имя: <code>{path.name}</code>\n"
            f"Размер: <b>{size}</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=file_actions_keyboard(rel),
        )
        return

    if data.startswith("download:"):
        rel = data.split(":", 1)[1]
        path = BASEDISK_DIR / rel
        if not path.exists():
            bot.answer_callback_query(call.id, "Файл не найден")
            return
        if path.name in PROTECTED_NAMES or path.name.startswith("."):
            bot.answer_callback_query(call.id, "Файл недоступен")
            return
        if path.stat().st_size > MAX_FILE_BYTES:
            bot.answer_callback_query(
                call.id,
                f"Файл больше {MAX_FILE_MB} MB",
                show_alert=True,
            )
            return
        estimate = estimate_seconds(path.stat().st_size)
        status_message = bot.send_message(
            call.message.chat.id,
            "⏳ <b>Отправляю файл</b>\nПрошло: <b>00:00</b>",
        )
        stop_event = start_status_updater(
            status_message.chat.id,
            status_message.message_id,
            "Отправляю файл",
            estimate,
        )
        try:
            bot.send_chat_action(call.message.chat.id, "upload_document")
            with path.open("rb") as handle:
                bot.send_document(call.message.chat.id, handle, caption=f"⬇️ {path.name}")
        finally:
            stop_event.set()
        bot.edit_message_text(
            "✅ <b>Файл отправлен</b>",
            status_message.chat.id,
            status_message.message_id,
            reply_markup=main_menu(),
        )
        return

    if data.startswith("delete:"):
        rel = data.split(":", 1)[1]
        path = BASEDISK_DIR / rel
        if not path.exists():
            bot.answer_callback_query(call.id, "Файл не найден")
            return
        if path.name in PROTECTED_NAMES or path.name.startswith("."):
            bot.answer_callback_query(call.id, "Файл недоступен")
            return
        path.unlink()
        bot.edit_message_text(
            "🗑 <b>Файл удален</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_menu(),
        )
        return

    bot.answer_callback_query(call.id, "Ок")


if __name__ == "__main__":
    ensure_basedisk()
    bot.infinity_polling(timeout=60, long_polling_timeout=60)
