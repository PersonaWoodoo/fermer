import asyncio
import html
import logging
import re
import sqlite3
import time
import xml.etree.ElementTree as ET

import aiohttp

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties


# ==================================================
# НАСТРОЙКИ
# ==================================================

BOT_TOKEN = "9140124203:AAG7NNJd84Dk0UmxVXNtVsilaSljjv5t3rk"

ADMIN_IDS = [8809751571]

CHANNEL_ID = "@farmer_info"

DB_NAME = "bonus_hunter.sqlite3"

CHECK_INTERVAL = 300

KEYWORDS = [
    "bonus",
    "reward",
    "promo",
    "promotion",
    "gift",
    "free",
    "бонус",
    "подарок",
    "награда",
    "промокод",
    "бесплатно",
    "акция"
]


# ==================================================
# ЛОГИ
# ==================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("BonusHunter")


# ==================================================
# БОТ
# ==================================================

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher()
router = Router()

dp.include_router(router)


# ==================================================
# БАЗА ДАННЫХ
# ==================================================

db = sqlite3.connect(DB_NAME)
db.row_factory = sqlite3.Row

db.execute("""
CREATE TABLE IF NOT EXISTS bonuses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    link TEXT DEFAULT '',
    source TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    created_at INTEGER
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT UNIQUE NOT NULL,
    active INTEGER DEFAULT 1
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS seen_items (
    link TEXT PRIMARY KEY
)
""")

db.commit()


# ==================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ==================================================

def is_admin(user_id):
    return user_id in ADMIN_IDS


def clean_html(text):
    text = re.sub(r"<[^>]*>", " ", text or "")
    return html.unescape(text).strip()


def escape(text):
    return html.escape(str(text or ""))


def get_bonus(bonus_id):
    return db.execute(
        "SELECT * FROM bonuses WHERE id = ?",
        (bonus_id,)
    ).fetchone()


def add_bonus(title, description="", link="", source="manual"):
    cursor = db.execute(
        """
        INSERT INTO bonuses
        (title, description, link, source, status, created_at)
        VALUES (?, ?, ?, ?, 'pending', ?)
        """,
        (
            title,
            description,
            link,
            source,
            int(time.time())
        )
    )

    db.commit()

    return cursor.lastrowid


def format_bonus(b):
    return (
        f"<b>{escape(b['title'])}</b>\n\n"
        f"{escape(b['description'])}\n\n"
        f"Источник: {escape(b['source'])}\n"
        f"Ссылка: {escape(b['link'])}\n"
        f"ID: {b['id']}"
    )


def parse_id(message):
    try:
        return int(message.text.split(maxsplit=1)[1])
    except (IndexError, ValueError):
        return None


# ==================================================
# START
# ==================================================

@router.message(Command("start"))
async def start(message: Message):
    await message.answer(
        "🎁 <b>Bonus Hunter</b>\n\n"
        "Бот для сбора и проверки бонусов.\n\n"
        "Команды: /help"
    )


# ==================================================
# HELP
# ==================================================

@router.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "<b>Команды Bonus Hunter</b>\n\n"
        "/add — добавить бонус\n"
        "/pending — список на проверке\n"
        "/verify ID — подтвердить бонус\n"
        "/publish ID — опубликовать бонус\n"
        "/delete ID — удалить бонус\n"
        "/history — история\n"
        "/report — статистика\n"
        "/source_add URL — добавить RSS\n"
        "/sources — список RSS"
    )


# ==================================================
# ADD BONUS
# ==================================================

@router.message(Command("add"))
async def add_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    parts = message.text.split("|", 2)

    title = parts[0].replace("/add", "", 1).strip()

    if not title:
        await message.answer(
            "Формат:\n"
            "/add Название | Описание | Ссылка"
        )
        return

    description = parts[1].strip() if len(parts) > 1 else ""
    link = parts[2].strip() if len(parts) > 2 else ""

    bonus_id = add_bonus(
        title,
        description,
        link
    )

    await message.answer(
        f"✅ Бонус добавлен.\nID: {bonus_id}\n"
        "Статус: ожидает проверки."
    )


# ==================================================
# PENDING
# ==================================================

@router.message(Command("pending"))
async def pending_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    rows = db.execute(
        """
        SELECT * FROM bonuses
        WHERE status = 'pending'
        ORDER BY id DESC LIMIT 20
        """
    ).fetchall()

    if not rows:
        await message.answer("Список пуст.")
        return

    for bonus in rows:
        await message.answer(format_bonus(bonus))


# ==================================================
# VERIFY
# ==================================================

@router.message(Command("verify"))
async def verify_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    bonus_id = parse_id(message)

    if not bonus_id:
        await message.answer("Использование: /verify ID")
        return

    bonus = get_bonus(bonus_id)

    if not bonus:
        await message.answer("Бонус не найден.")
        return

    db.execute(
        "UPDATE bonuses SET status = 'verified' WHERE id = ?",
        (bonus_id,)
    )

    db.commit()

    await message.answer(
        f"✅ Бонус #{bonus_id} подтверждён."
    )


# ==================================================
# PUBLISH
# ==================================================

@router.message(Command("publish"))
async def publish_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    bonus_id = parse_id(message)

    if not bonus_id:
        await message.answer("Использование: /publish ID")
        return

    bonus = get_bonus(bonus_id)

    if not bonus:
        await message.answer("Бонус не найден.")
        return

    if bonus["status"] != "verified":
        await message.answer(
            "Сначала подтверди бонус: /verify ID"
        )
        return

    if not CHANNEL_ID or CHANNEL_ID == "@YOUR_CHANNEL":
        await message.answer(
            "Укажи свой канал в CHANNEL_ID."
        )
        return

    try:
        await bot.send_message(
            CHANNEL_ID,
            format_bonus(bonus),
            disable_web_page_preview=True
        )

        db.execute(
            "UPDATE bonuses SET status = 'published' WHERE id = ?",
            (bonus_id,)
        )

        db.commit()

        await message.answer("📢 Бонус опубликован!")

    except Exception:
        logger.exception("Ошибка публикации")

        await message.answer(
            "Ошибка публикации. Проверь CHANNEL_ID "
            "и права бота в канале."
        )


# ==================================================
# DELETE
# ==================================================

@router.message(Command("delete"))
async def delete_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    bonus_id = parse_id(message)

    if not bonus_id:
        await message.answer("Использование: /delete ID")
        return

    db.execute(
        "DELETE FROM bonuses WHERE id = ?",
        (bonus_id,)
    )

    db.commit()

    await message.answer("🗑 Запись удалена, если существовала.")


# ==================================================
# HISTORY
# ==================================================

@router.message(Command("history"))
async def history_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    rows = db.execute(
        """
        SELECT * FROM bonuses
        ORDER BY id DESC LIMIT 20
        """
    ).fetchall()

    if not rows:
        await message.answer("История пока пустая.")
        return

    for bonus in rows:
        await message.answer(
            f"ID: {bonus['id']}\n"
            f"Название: {escape(bonus['title'])}\n"
            f"Статус: {escape(bonus['status'])}"
        )


# ==================================================
# REPORT
# ==================================================

@router.message(Command("report"))
async def report_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    rows = db.execute(
        """
        SELECT status, COUNT(*) AS total
        FROM bonuses
        GROUP BY status
        """
    ).fetchall()

    stats = {
        row["status"]: row["total"]
        for row in rows
    }

    await message.answer(
        "<b>📊 Статистика</b>\n\n"
        f"Ожидают: {stats.get('pending', 0)}\n"
        f"Подтверждены: {stats.get('verified', 0)}\n"
        f"Опубликованы: {stats.get('published', 0)}"
    )


# ==================================================
# ADD RSS SOURCE
# ==================================================

@router.message(Command("source_add"))
async def source_add(message: Message):

    if not is_admin(message.from_user.id):
        return

    try:
        url = message.text.split(maxsplit=1)[1].strip()
    except IndexError:
        await message.answer(
            "Использование: /source_add URL"
        )
        return

    if not url.startswith(("http://", "https://")):
        await message.answer("Неверный URL.")
        return

    try:
        db.execute(
            "INSERT INTO sources (url) VALUES (?)",
            (url,)
        )

        db.commit()

        await message.answer("📡 RSS добавлен.")

    except sqlite3.IntegrityError:
        await message.answer("Этот RSS уже существует.")


# ==================================================
# SOURCES
# ==================================================

@router.message(Command("sources"))
async def sources_command(message: Message):

    if not is_admin(message.from_user.id):
        return

    rows = db.execute(
        "SELECT * FROM sources ORDER BY id DESC"
    ).fetchall()

    if not rows:
        await message.answer("Источников пока нет.")
        return

    for row in rows:
        await message.answer(
            f"ID: {row['id']}\n"
            f"URL: {escape(row['url'])}\n"
            f"Активен: {'Да' if row['active'] else 'Нет'}"
        )


# ==================================================
# RSS MONITOR
# ==================================================

async def fetch_rss(session, url):

    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=20)
        ) as response:

            response.raise_for_status()
            content = await response.text()

        root = ET.fromstring(content)

        items = root.findall(".//item")

        if not items:
            items = root.findall(
                ".//{http://www.w3.org/2005/Atom}entry"
            )

        for item in items[:30]:

            title = clean_html(
                item.findtext("title")
                or item.findtext(
                    "{http://www.w3.org/2005/Atom}title"
                )
                or ""
            )

            description = clean_html(
                item.findtext("description")
                or item.findtext(
                    "{http://www.w3.org/2005/Atom}summary"
                )
                or ""
            )

            link = item.findtext("link") or ""

            if not link:
                atom_link = item.find(
                    "{http://www.w3.org/2005/Atom}link"
                )

                if atom_link is not None:
                    link = atom_link.attrib.get("href", "")

            combined = (title + " " + description).lower()

            if not any(
                keyword in combined
                for keyword in KEYWORDS
            ):
                continue

            if not title:
                continue

            if db.execute(
                "SELECT 1 FROM seen_items WHERE link = ?",
                (link,)
            ).fetchone():
                continue

            db.execute(
                "INSERT INTO seen_items (link) VALUES (?)",
                (link,)
            )

            add_bonus(
                title,
                description[:1000],
                link,
                url
            )

            logger.info("Найден новый бонус: %s", title)

        db.commit()

    except Exception:
        logger.exception("Ошибка RSS: %s", url)


async def rss_worker():

    await asyncio.sleep(5)

    while True:

        try:
            sources = db.execute(
                "SELECT url FROM sources WHERE active = 1"
            ).fetchall()

            if sources:
                async with aiohttp.ClientSession() as session:

                    for source in sources:
                        await fetch_rss(
                            session,
                            source["url"]
                        )

        except Exception:
            logger.exception("Ошибка RSS worker")

        await asyncio.sleep(CHECK_INTERVAL)


# ==================================================
# MAIN
# ==================================================

async def main():

    if (
        not BOT_TOKEN
        or BOT_TOKEN == "9140124203:AAG7NNJd84Dk0UmxVXNtVsilaSljjv5t3rk"
    ):
        print("ОШИБКА: вставь новый токен в BOT_TOKEN.")
        return

    print("================================")
    print("       BONUS HUNTER")
    print("================================")
    print("Бот запускается...")

    worker = asyncio.create_task(rss_worker())

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)

    finally:
        worker.cancel()

        try:
            await worker
        except asyncio.CancelledError:
            pass

        await bot.session.close()
        db.close()

        print("Бот остановлен.")


if __name__ == "__main__":
    asyncio.run(main())
