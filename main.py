Python

import asyncio
import html
import logging
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message


# =========================
# НАСТРОЙКИ
# =========================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

DB_NAME = "bonus_hunter.sqlite3"
CHECK_INTERVAL = 300

KEYWORDS = (
    "бонус",
    "промокод",
    "промо-код",
    "подарок",
    "награда",
    "reward",
    "bonus",
    "promo code",
    "promo",
    "giveaway",
    "free",
    "бесплатно",
    "акция",
    "розыгрыш",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("bonus_hunter")

dp = Dispatcher()
db = None


# =========================
# БАЗА ДАННЫХ
# =========================

class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.create_tables()

    def create_tables(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS bonuses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            url TEXT,
            source TEXT,
            status TEXT DEFAULT 'pending',
            created_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            enabled INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS seen_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL
        );
        """)
        self.conn.commit()

    def add_bonus(self, title, description="", url="", source="manual"):
        if url:
            exists = self.conn.execute(
                "SELECT id FROM bonuses WHERE url = ?",
                (url,)
            ).fetchone()

            if exists:
                return None

        cursor = self.conn.execute("""
            INSERT INTO bonuses
            (title, description, url, source, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
        """, (
            title[:500],
            description[:3000],
            url[:1500],
            source[:500],
            int(time.time())
        ))

        self.conn.commit()
        return cursor.lastrowid

    def get_bonus(self, bonus_id):
        return self.conn.execute(
            "SELECT * FROM bonuses WHERE id = ?",
            (bonus_id,)
        ).fetchone()

    def get_pending(self):
        return self.conn.execute("""
            SELECT * FROM bonuses
            WHERE status = 'pending'
            ORDER BY id DESC
            LIMIT 30
        """).fetchall()

    def get_history(self):
        return self.conn.execute("""
            SELECT * FROM bonuses
            ORDER BY id DESC
            LIMIT 20
        """).fetchall()

    def set_status(self, bonus_id, status):
        self.conn.execute(
            "UPDATE bonuses SET status = ? WHERE id = ?",
            (status, bonus_id)
        )
        self.conn.commit()

    def delete_bonus(self, bonus_id):
        self.conn.execute(
            "DELETE FROM bonuses WHERE id = ?",
            (bonus_id,)
        )
        self.conn.commit()

    def add_source(self, url):
        try:
            self.conn.execute(
                "INSERT INTO sources (url) VALUES (?)",
                (url,)
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def get_sources(self):
        return self.conn.execute(
            "SELECT * FROM sources ORDER BY id DESC"
        ).fetchall()

    def mark_seen(self, url):
        try:
            self.conn.execute(
                "INSERT INTO seen_items (url) VALUES (?)",
                (url,)
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def close(self):
        self.conn.close()


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def is_admin(message: Message):
    return (
        message.from_user is not None
        and message.from_user.id in ADMIN_IDS
    )


def clean_html(value):
    value = re.sub(r"<[^>]*>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def contains_keywords(text):
    text = (text or "").lower()
    return any(word in text for word in KEYWORDS)


def safe(value):
    return html.escape(str(value or ""))


def get_entry_link(entry):
    link = entry.findtext("link")

    if link:
        return link.strip()

    for item in entry:
        if item.tag.endswith("link"):
            href = item.attrib.get("href")
            if href:
                return href.strip()

    return ""


def get_entry_text(entry):
    title = ""
    description = ""

    for item in entry:
        tag = item.tag.lower()

        if tag.endswith("title"):
            title = item.text or ""

        elif (
            tag.endswith("description")
            or tag.endswith("summary")
            or tag.endswith("encoded")
        ):
            description = item.text or ""

    return clean_html(title), clean_html(description)


# =========================
# RSS
# =========================

async def fetch_rss(session, feed_url):
    try:
        timeout = aiohttp.ClientTimeout(total=25)

        async with session.get(
            feed_url,
            timeout=timeout,
            headers={"User-Agent": "BonusHunter/1.0"}
        ) as response:

            if response.status != 200:
                logger.warning(
                    "RSS вернул статус %s: %s",
                    response.status,
                    feed_url
                )
                return

            content = await response.text()

        root = ET.fromstring(content)

        entries = []

        for element in root.iter():
            if element.tag.endswith("item") or element.tag.endswith("entry"):
                entries.append(element)

        for entry in entries:
            title, description = get_entry_text(entry)
            link = get_entry_link(entry)

            if not title or not link:
                continue

            combined = title + " " + description

            if not contains_keywords(combined):
                continue

            if not db.mark_seen(link):
                continue

            bonus_id = db.add_bonus(
                title=title,
                description=description,
                url=link,
                source=feed_url
            )

            if bonus_id:
                logger.info("Новое предложение #%s: %s", bonus_id, title)

    except ET.ParseError:
        logger.warning("Не удалось разобрать RSS: %s", feed_url)

    except Exception:
        logger.exception("Ошибка RSS: %s", feed_url)


async def rss_worker():
    logger.info("RSS-проверка запущена")

    while True:
        try:
            sources = db.get_sources()

            async with aiohttp.ClientSession() as session:
                for source in sources:
                    if source["enabled"]:
                        await fetch_rss(session, source["url"])

        except Exception:
            logger.exception("Ошибка RSS worker")

        await asyncio.sleep(CHECK_INTERVAL)


# =========================
# КОМАНДЫ ПОЛЬЗОВАТЕЛЯ
# =========================

@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "🎁 <b>Bonus Hunter</b>\n\n"
        "Бот собирает бонусы, промокоды и акции.\n\n"
        "Команды:\n"
        "/help — помощь\n"
        "/report — сообщить о предложении"
    )


@dp.message(Command("help"))
async def cmd_help(message: Message):
    text = (
        "📚 <b>Команды Bonus Hunter</b>\n\n"
        "<b>Пользователи:</b>\n"
        "/start — запуск\n"
        "/report — сообщение о предложении\n\n"
        "<b>Администраторы:</b>\n"
        "/add — добавить предложение\n"
        "/pending — очередь проверки\n"
        "/verify ID — подтвердить предложение\n"
        "/publish ID — опубликовать подтверждённое\n"
        "/delete ID — удалить предложение\n"
        "/history — последние предложения\n"
        "/source_add URL — добавить RSS\n"
        "/sources — список RSS-источников"
    )

    await message.answer(text)


@dp.message(Command("report"))
async def cmd_report(message: Message):
    await message.answer(
        "Отправь администратору информацию о найденном бонусе "
        "через команду /add."
    )


# =========================
# АДМИНИСТРАТОР
# =========================

@dp.message(Command("add"))
async def cmd_add(message: Message):
    if not is_admin(message):
        return

    text = message.text or ""
    parts = text.split(maxsplit=1)

    if len(parts) < 2:
        await message.answer(
            "Формат:\n"
            "<code>/add Название | Описание | Ссылка</code>"
        )
        return

    fields = [x.strip() for x in parts[1].split("|", 2)]

    title = fields[0]
    description = fields[1] if len(fields) > 1 else ""
    url = fields[2] if len(fields) > 2 else ""

    if not title:
        await message.answer("Название не может быть пустым.")
        return

    bonus_id = db.add_bonus(
        title=title,
        description=description,
        url=url,
        source="manual"
    )

    if bonus_id is None:
        await message.answer("Такое предложение уже существует.")
        return

    await message.answer(
        f"✅ Добавлено предложение #{bonus_id}\n"
        "Статус: ожидает проверки."
    )


@dp.message(Command("pending"))
async def cmd_pending(message: Message):
    if not is_admin(message):
        return

    bonuses = db.get_pending()

    if not bonuses:
        await message.answer("📭 Очередь проверки пуста.")
        return

    for bonus in bonuses:
        text = (
            f"🆕 <b>Предложение #{bonus['id']}</b>\n\n"
            f"<b>{safe(bonus['title'])}</b>\n\n"
            f"{safe(bonus['description'])[:1500]}\n\n"
            f"Источник: {safe(bonus['source'])}\n"
            f"Ссылка: {safe(bonus['url'])}\n\n"
            f"/verify {bonus['id']} — подтвердить\n"
            f"/delete {bonus['id']} — удалить"
        )

        await message.answer(text)


@dp.message(Command("verify"))
async def cmd_verify(message: Message):
    if not is_admin(message):
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: /verify ID")
        return

    bonus_id = int(parts[1])
    bonus = db.get_bonus(bonus_id)

    if not bonus:
        await message.answer("Предложение не найдено.")
        return

    db.set_status(bonus_id, "verified")

    await message.answer(
        f"✅ Предложение #{bonus_id} подтверждено.\n"
        f"Для публикации используй /publish {bonus_id}"
    )


@dp.message(Command("publish"))
async def cmd_publish(message: Message):
    if not is_admin(message):
        return

    if not CHANNEL_ID:
        await message.answer(
            "Ошибка: укажи CHANNEL_ID в переменных окружения."
        )
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: /publish ID")
        return

    bonus_id = int(parts[1])
    bonus = db.get_bonus(bonus_id)

    if not bonus:
        await message.answer("Предложение не найдено.")
        return

    if bonus["status"] != "verified":
        await message.answer(
            "⛔ Сначала подтверди предложение командой /verify ID."
        )
        return

    title = safe(bonus["title"])
    description = safe(bonus["description"])
    url = safe(bonus["url"])

    text = (
        f"🎁 <b>{title}</b>\n\n"
        f"{description}\n\n"
    )

    if url:
        text += f'🔗 <a href="{url}">Открыть предложение</a>\n\n'

    text += "📢 <i>Bonus Hunter</i>"

    try:
        await message.bot.send_message(
            chat_id=CHANNEL_ID,
            text=text,
            disable_web_page_preview=False
        )

        db.set_status(bonus_id, "published")

        await message.answer(
            f"🚀 Предложение #{bonus_id} опубликовано!"
        )

    except Exception as error:
        logger.exception("Ошибка публикации")

        await message.answer(
            "Не удалось опубликовать сообщение.\n"
            f"Ошибка: {safe(str(error))[:700]}"
        )


@dp.message(Command("delete"))
async def cmd_delete(message: Message):
    if not is_admin(message):
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: /delete ID")
        return

    bonus_id = int(parts[1])

    if not db.get_bonus(bonus_id):
        await message.answer("Предложение не найдено.")
        return

    db.delete_bonus(bonus_id)

    await message.answer(
        f"🗑 Предложение #{bonus_id} удалено."
    )


@dp.message(Command("history"))
async def cmd_history(message: Message):
    if not is_admin(message):
        return

    bonuses = db.get_history()

    if not bonuses:
        await message.answer("История пока пуста.")
        return

    for bonus in bonuses:
        await message.answer(
            f"#{bonus['id']} — <b>{safe(bonus['title'])}</b>\n"
            f"Статус: {safe(bonus['status'])}\n"
            f"Источник: {safe(bonus['source'])}"
        )


# =========================
# RSS-ИСТОЧНИКИ
# =========================

@dp.message(Command("source_add"))
async def cmd_source_add(message: Message):
    if not is_admin(message):
        return

    parts = (message.text or "").split(maxsplit=1)

    if len(parts) < 2:
        await message.answer(
            "Формат: /source_add https://example.com/feed.xml"
        )
        return

    url = parts[1].strip()

    if not url.startswith(("https://", "http://")):
        await message.answer("Укажи корректный HTTP или HTTPS адрес.")
        return

    result = db.add_source(url)

    if result:
        await message.answer("✅ RSS-источник добавлен.")
    else:
        await message.answer("Этот источник уже добавлен.")


@dp.message(Command("sources"))
async def cmd_sources(message: Message):
    if not is_admin(message):
        return

    sources = db.get_sources()

    if not sources:
        await message.answer(
            "Список источников пуст.\n"
            "Добавь источник командой /source_add URL"
        )
        return

    text = "<b>RSS-источники:</b>\n\n"

    for source in sources:
        text += (
            f"#{source['id']} — {safe(source['url'])}\n"
            f"Активен: {'да' if source['enabled'] else 'нет'}\n\n"
        )

    await message.answer(text)


# =========================
# ЗАПУСК
# =========================

async def main():
    global db

    if not BOT_TOKEN or ":" not in BOT_TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавь его в переменные окружения."
        )

    if not ADMIN_IDS:
        raise RuntimeError(
            "Не заданы ADMIN_IDS. Укажи Telegram ID администратора."
        )

    if not CHANNEL_ID:
        logger.warning(
            "CHANNEL_ID не задан. Публикация будет недоступна."
        )

    db = Database(DB_NAME)

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        )
    )

    worker = asyncio.create_task(rss_worker())

    logger.info("Bonus Hunter запущен")

    try:
        await dp.start_polling(bot)

    finally:
        worker.cancel()

        try:
            await worker
        except asyncio.CancelledError:
            pass

        await bot.session.close()
        db.close()

        logger.info("Бот остановлен")


if __name__ == "__main__":
    asyncio.run(main())
