import asyncio
import logging
import os
from datetime import datetime, timezone
from urllib.parse import urlparse

import aiohttp
import feedparser
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from dotenv import load_dotenv

from database import Database

load_dotenv()
logging.basicConfig(
 level=os.getenv("LOG_LEVEL", "INFO"),
 format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("bonus_hunter")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
DB_PATH = os.getenv("DB_PATH", "bonus_hunter.sqlite3")
ADMIN_IDS = {
 int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
 if x.strip().isdigit()
}
RSS_INTERVAL = max(60, int(os.getenv("RSS_INTERVAL_SECONDS", "300")))

if not BOT_TOKEN:
 raise RuntimeError("Укажите BOT_TOKEN в .env")
if not ADMIN_IDS:
 raise RuntimeError("Укажите хотя бы один числовой Telegram ID в ADMIN_IDS")

db = Database(DB_PATH)
dp = Dispatcher()


def is_admin(message: Message) -> bool:
 return bool(message.from_user and message.from_user.id in ADMIN_IDS)


async def admin_only(message: Message) -> bool:
 if not is_admin(message):
 await message.answer("⛔ Эта команда доступна только администраторам.")
 return False
 return True


def split_fields(raw: str, expected: int):
 parts = [p.strip() for p in raw.split("|")]
 if len(parts) != expected or any(not p for p in parts):
 raise ValueError(f"Нужно указать {expected} непустых полей, разделенных символом |.")
 return parts


def valid_http_url(url: str) -> bool:
 p = urlparse(url)
 return p.scheme in ("http", "https") and bool(p.netloc)


def format_bonus(b: dict) -> str:
 return (
 "🎁 <b>НОВЫЙ БОНУС</b>\n\n"
 f"📌 <b>Источник:</b> {html_escape(b['source_name'])}\n"
 f"🎁 <b>Награда:</b> {html_escape(b['reward'])}\n"
 f"🔢 <b>Количество:</b> {html_escape(b['quantity'] or 'Не указано')}\n"
 f"📝 <b>Условия:</b> {html_escape(b['conditions'] or 'Не указаны')}\n"
 f"📅 <b>Дата обнаружения:</b> {html_escape(b['discovered_at'])}\n"
 f"🔗 <a href=\"{html_escape(b['source_url'])}\">Ссылка на источник</a>"
 )


def html_escape(value: str) -> str:
 return (str(value).replace("&", "&amp;").replace("<", "<")
 .replace(">", ">").replace('"', """))


async def publish_bonus(bot: Bot, bonus_id: int) -> str:
 if not CHANNEL_ID:
 return "Не задан CHANNEL_ID в .env."
 bonus = await db.get_bonus(bonus_id)
 if not bonus:
 return "Запись не найдена."
 if not bonus["verified"]:
 return "Сначала подтвердите запись командой /verify ID."
 if bonus["published"]:
 return "Эта запись уже опубликована."
 try:
 sent = await bot.send_message(CHANNEL_ID, format_bonus(bonus), disable_web_page_preview=True)
 await db.mark_published(bonus_id, sent.message_id)
 return f"✅ Бонус #{bonus_id} опубликован."
 except Exception:
 log.exception("Не удалось опубликовать бонус %s", bonus_id)
 return "Не удалось опубликовать. Проверьте CHANNEL_ID и права бота в канале."

@dp.message(Command("start"))
async def start(message: Message):
 await message.answer(
 "👋 <b>Bonus Hunter</b>\n"
 "Бот собирает предложения из добавленных публичных RSS-источников "
 "и Telegram-каналов, сохраняет их и отправляет на проверку.\n\n"
 "Для списка команд: /help",
 parse_mode="HTML",
 )


@dp.message(Command("help"))
async def help_cmd(message: Message):
 await message.answer(
 "<b>Команды Bonus Hunter</b>\n\n"
 "/source_add URL | название — добавить RSS/Atom-источник\n/telegram_add https://t.me/channel | название — добавить Telegram-канал\n"
 "/sources — список источников\n"
 "/add источник_ID | награда | количество | условия | ссылка — добавить вручную\n"
 "/verify ID — подтвердить предложение и опубликовать его\n"
 "/publish ID — опубликовать подтвержденное предложение\n"
 "/report — статистика\n"
 "/history — последние записи\n"
 "/delete ID — удалить запись\n\n"
 "Новые записи из RSS и подключенных Telegram-каналов попадают в базу "
 "как неподтвержденные. Публикация выполняется только после проверки.\n"
 "Telegram-источник должен быть публичным, а бот должен быть добавлен "
 "в этот канал с правом получать публикации.",
 parse_mode="HTML",
 )


@dp.message(Command("source_add"))
async def source_add(message: Message, command: CommandObject):
 if not await admin_only(message):
 return
 try:
 url, name = split_fields(command.args or "", 2)
 if not valid_http_url(url):
 raise ValueError("Укажите корректный URL, начинающийся с http:// или https://.")
 source_id = await db.add_source(name, url, "rss")
 await message.answer(f"✅ Источник добавлен. ID: <b>{source_id}</b>", parse_mode="HTML")
 except ValueError as e:
 await message.answer(f"Формат: /source_add URL | название\n{e}")


@dp.message(Command("telegram_add"))
async def telegram_add(message: Message, command: CommandObject):
 if not await admin_only(message):
 return
 try:
 url, name = split_fields(command.args or "", 2)
 parsed = urlparse(url)
 if parsed.scheme not in ("http", "https") or parsed.netloc not in ("t.me", "www.t.me"):
 raise ValueError("Укажите публичную ссылку вида https://t.me/channelname.")
 channel_name = parsed.path.strip("/").split("/")[0]
 if not channel_name or channel_name.startswith("+"):
 raise ValueError("Нужна ссылка на публичный канал с именем пользователя.")
 source_id = await db.add_source(name, f"https://t.me/{channel_name}", "telegram")
 await message.answer(
 f"✅ Telegram-источник добавлен. ИДЕНТИФИКАТОР: <b>{source_id}</b>. "
 "Теперь добавьте бота в этот канал, чтобы получать новые публикации.",
 parse_mode="HTML",
 )
 except ValueError as e:
 await message.answer(f"Формат: /telegram_add https://t.me/channelname | название\\n{e}")


@dp.message(команда("источники"))
источники асинхронного определения (сообщение: Message):
 если нет, ожидает только admin_only(сообщение):
 возвращает 
 строки = ожидают db.list_sources()
 если нет строк:
 await message.answer("Источников пока нет.")
 return 
 текст = "\n".присоединиться(
 f"#{r['id']} — {html_escape(r['name'])} ({r['kind']})\n{html_escape(r['url'])}"
 для r в строках
 ) 
 ожидает сообщения.ответ("<b>Источники:</b>\n" + текст, parse_mode="HTML", disable_web_page_preview=True)


@dp.message(команда("добавить"))
асинхронное определение add_bonus(сообщение: Message, команда: CommandObject):
 если нет, ожидает только admin_only(сообщение):
 возврат 
попробуйте: 
 sid, награда, количество, условия, url = split_fields(команда.аргументы или "", 5) 
 если нет, sid.isdigit():
 raise ValueError("ID источника должен быть числом.")
 if not valid_http_url(url):
 raise ValueError("Ссылка должна быть корректным http(s)-адресом.")
 source = await db.get_source(int(sid))
 if not source:
 raise ValueError("Источник с таким ID не найден.")
 bid, created = await db.add_bonus(
 source_id=int(sid), title=reward, reward=reward, quantity=quantity,
 conditions=conditions, source_url=url, discovered_at=now_string(),
 external_key=f"manual:{int(datetime.now().timestamp()*1000000)}",
 )
 await message.answer(
 f"✅ Запись #{bid} добавлена и ожидает проверки." if created
 else f"Такая запись уже существует: #{bid}."
 )
 except ValueError as e:
 await message.answer(
 "Формат: /add источник_ID | награда | количество | условия | ссылка\n" + str(e)
 )


@dp.message(Command("verify"))
async def verify(message: Message, command: CommandObject, bot: Bot):
 if not await admin_only(message):
 return
 if not command.args or not command.args.strip().isdigit():
 await message.answer("Использование: /verify ID")
 return
 bid = int(command.args.strip())
 if not await db.mark_verified(bid):
 await message.answer("Запись не найдена.")
 return
 result = await publish_bonus(bot, bid)
 await message.answer("✅ Предложение отмечено как подтвержденное.\n" + result)


@dp.message(Command("publish"))
async def publish(message: Message, command: CommandObject, bot: Bot):
 if not await admin_only(message):
 return
 if not command.args or not command.args.strip().isdigit():
 await message.answer("Использование: /publish ID")
 return
 await message.answer(await publish_bonus(bot, int(command.args.strip())))


@dp.message(Command("report"))
async def report(message: Message):
 if not await admin_only(message):
 return
 stats = await db.stats()
 await message.answer(
 "<b>📊 Статистика Bonus Hunter</b>\n"
 f"Источников: {stats['sources']}\n"
 f"Всего предложений: {stats['bonuses']}\n"
 f"Подтверждено: {stats['verified']}\n"
 f"Опубликовано: {stats['published']}\n"
 f"Ожидает проверки: {stats['pending']}",
 parse_mode="HTML",
 )


@dp.message(Command("history"))
async def history(message: Message):
 if not await admin_only(message):
 return
 rows = await db.history(15)
 if not rows:
 await message.answer("История пока пуста.")
 return
 lines = []
 for r in rows:
 status = "опубликован" if r["published"] else ("подтверждён" if r["verified"] else "на проверке")
 lines.append(f"#{r['id']} — {html_escape(r['reward'])} · {status} · {r['discovered_at']}")
 await message.answer("<b>Последние предложения:</b>\n" + "\n".join(lines), parse_mode="HTML")


@dp.message(Command("delete"))
async def delete(message: Message, command: CommandObject):
 if not await admin_only(message):
 return
 if not command.args or not command.args.strip().isdigit():
 await message.answer("Использование: /delete ID")
 return
 if await db.delete_bonus(int(command.args.strip())):
 await message.answer("🗑 Запись удалена.")
 else:
 await message.answer("Запись не найдена.")


def now_string() -> str:
 return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


async def ingest_rss(session: aiohttp.ClientSession):
 sources = await db.list_sources(kind="rss")
 for source in sources:
 Пытаться:
 async with session.get(source["url"], timeout=aiohttp.ClientTimeout(total=20)) as resp:
 resp.raise_for_status()
 raw = await resp.read()
 parsed = feedparser.parse(raw)
 for entry in parsed.entries[:30]:
 title = (entry.get("title") or "Новое предложение").strip()[:300]
 summary = (entry.get("summary") or entry.get("description") or "").strip()
 link = (entry.get("link") or source["url"]).strip()
 if not valid_http_url(link):
 link = source["url"]
 content = f"{title}\n{summary}".lower()
 keywords = ("бонус", "bonus", "free", "бесплат", "подар", "gift", "reward", "награ")
 if not any(k in content for k in keywords):
 continue
 ext = entry.get("id") or entry.get("guid") or link
 await db.add_bonus(
 source_id=source["id"], title=title, reward=title,
 quantity="", conditions=summary[:1500],
 source_url=link, discovered_at=now_string(),
 external_key=str(ext)[:900],
 )
 except Exception:
 log.exception("Ошибка чтения RSS-источника #%s", source["id"])


@dp.channel_post()
async def channel_post(message: Message):
 # Bot API доставляет новые сообщения в каналы, в которые добавлен бот.
 chat_id = str(message.chat.id)
 username = f"https://t.me/{message.chat.username}" if message.chat.username else chat_id
 source = await db.find_telegram_source(chat_id, username)
 if not source:
 return
 text_content = message.text or message.caption or ""
 if not text_content:
 return
 link = f"https://t.me/{message.chat.username}/{message.message_id}" if message.chat.username else source["url"]
 await db.add_bonus(
 source_id=source["id"], title=text_content[:300], reward=text_content[:300],
 quantity="", conditions=text_content[:1500], source_url=link,
 discovered_at=now_string(), external_key=f"tg:{chat_id}:{message.message_id}",
 )


async def rss_worker():
 headers = {"User-Agent": "BonusHunter/1.0 (+RSS reader)"}
 async with aiohttp.ClientSession(headers=headers) as session:
 while True:
 Пытаться:
 await ingest_rss(session)
 except Exception:
 log.exception("Ошибка фонового RSS-цикла")
 await asyncio.sleep(RSS_INTERVAL)


async def main():
 await db.connect()
 bot = Bot(BOT_TOKEN)
 worker = asyncio.create_task(rss_worker())
 try:
 log.info("Bonus Hunter запущен")
 await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
 finally:
 worker.cancel()
 try:
 await worker
 except asyncio.CancelledError:
 pass
 await bot.session.close()
 await db.close()


if __name__ == "__main__":
 asyncio.run(main())
