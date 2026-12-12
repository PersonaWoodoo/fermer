import aiosqlite
import hashlib
from datetime import datetime, timezone


class Database:
 def __init__(self, path: str):
 self.path = path
 self.conn = None

 async def connect(self):
 self.conn = await aiosqlite.connect(self.path)
 self.conn.row_factory = aiosqlite.Строка
 await self.conn.execute("PRAGMA journal_mode=WAL")
 await self.conn.execute("PRAGMA foreign_keys=ON")
 await self.conn.executescript("""
 CREATE TABLE IF NOT EXISTS sources (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL,
 url TEXT NOT NULL UNIQUE,
 kind TEXT NOT NULL DEFAULT 'rss',
 created_at TEXT NOT NULL
 );
 CREATE TABLE IF NOT EXISTS bonuses (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 title TEXT NOT NULL,
 reward TEXT NOT NULL,
 quantity TEXT NOT NULL DEFAULT '',
 conditions TEXT NOT NULL DEFAULT '',
 source_url TEXT NOT NULL,
 discovered_at TEXT NOT NULL,
 external_key TEXT NOT NULL,
 ТЕКСТ content_hash НЕ РАВЕН НУЛЮ, УНИКАЛЬНЫЙ, 
 проверенное ЦЕЛОЕ ЧИСЛО НЕ РАВНО НУЛЮ ПО УМОЛЧАНИЮ 0, 
 опубликованное ЦЕЛОЕ ЧИСЛО НЕ РАВНО НУЛЮ ПО УМОЛЧАНИЮ 0, 
 опубликованное ЦЕЛОЕ число_message_id, 
 созданный ТЕКСТ НЕ РАВЕН НУЛЮ
 );
 СОЗДАЙТЕ ИНДЕКС, ЕСЛИ НЕ СУЩЕСТВУЕТ idx_bonuses_created ДЛЯ бонусов(created_at DESC);
 """)
 ожидание self.conn.commit()

 асинхронное закрытие def (self):
 if self.conn: 
 ожидает self.conn.close()
 self.conn = Нет

 асинхронное определение add_source(self, имя, URL, kind="rss"):
 cur = ожидает самостоятельного выполнения.conn.execute(
 "ВСТАВИТЬ В исходные ЗНАЧЕНИЯ(name,url,kind,created_at)(?,?,?,?)", 
 (name[:120], url, kind, datetime.now(часовой пояс.utc).isoformat()), 
) 
 ожидание self.conn.commit()
 вернуть cur.lastrowid

 список асинхронных определений (self, kind=None):
 если добрый:
 cur = await self.conn.execute("ВЫБРАТЬ * ИЗ источников, ГДЕ kind=? ЗАКАЗАТЬ ПО ИДЕНТИФИКАТОРУ", (вид,))
 else: 
 cur = ожидание self.conn.execute("ВЫБРАТЬ * ИЗ источников В ПОРЯДКЕ ПО идентификатору")
 возвращает [dict(r) для r в await cur.fetchall()]

 асинхронное определение get_source(self, source_id):
 cur = await self.conn.execute("SELECT * FROM sources WHERE id=?", (source_id,))
 row = await cur.fetchone()
 return dict(row) if row else None

 async def find_telegram_source(self, chat_id, public_url):
 cur = await self.conn.execute(
 "SELECT * FROM sources WHERE kind='telegram' AND (url=? OR url=?) LIMIT 1",
 (chat_id, public_url),
 )
 row = await cur.fetchone()
 return dict(row) if row else None

 async def add_bonus(self, source_id, title, reward, quantity, conditions,
 source_url, discovered_at, external_key):
 fingerprint = hashlib.sha256(
 (str(source_id) + "|" + str(external_key)).encode("utf-8")
 ).hexdigest()
 cur = await self.conn.execute(
 "SELECT id FROM bonuses WHERE content_hash=?", (fingerprint,)
 )
 existing = await cur.fetchone()
 if existing:
 return existing["id"], False
 cur = await self.conn.execute("""
 INSERT INTO bonuses(
 source_id,title,reward,quantity,conditions,source_url,
 discovered_at,external_key,content_hash,created_at
 ) VALUES(?,?,?,?,?,?,?,?,?,?)
 """, (
 source_id, title[:300], reward[:1000], quantity[:300],
 conditions[:2000], source_url[:1000], discovered_at[:80],
 external_key[:900], fingerprint, datetime.now(timezone.utc).isoformat()
 ))
 await self.conn.commit()
 return cur.lastrowid, True

 async def get_bonus(self, bonus_id):
 cur = await self.conn.execute("""
 SELECT b.*, s.name AS source_name
 FROM bonuses b JOIN sources s ON s.id=b.source_id WHERE b.id=?
 """, (bonus_id,))
 row = await cur.fetchone()
 return dict(row) if row else None

 async def mark_verified(self, bonus_id):
 cur = await self.conn.execute("UPDATE bonuses SET verified=1 WHERE id=?", (bonus_id,))
 await self.conn.commit()
 return cur.rowcount > 0

 async def mark_published(self, bonus_id, message_id):
 await self.conn.execute(
 "UPDATE bonuses SET published=1,published_message_id=? WHERE id=?",
 (message_id, bonus_id),
 )
 await self.conn.commit()

 async def delete_bonus(self, bonus_id):
 cur = await self.conn.execute("DELETE FROM bonuses WHERE id=?", (bonus_id,))
 await self.conn.commit()
 return cur.rowcount > 0

 async def history(self, limit=15):
 cur = await self.conn.execute("""
 SELECT b.*, s.name AS source_name FROM bonuses b
 JOIN sources s ON s.id=b.source_id ORDER BY b.id DESC LIMIT ?
 """, (limit,))
 return [dict(r) for r in await cur.fetchall()]

 async def stats(self):
 cur = await self.conn.execute("""
 выбирать
 (SELECT COUNT(*) FROM sources) AS sources,
 (SELECT COUNT(*) FROM bonuses) AS bonuses,
 (SELECT COUNT(*) FROM bonuses WHERE verified=1) AS verified,
 (SELECT COUNT(*) FROM bonuses WHERE published=1) AS published,
 (SELECT COUNT(*) FROM bonuses WHERE verified=0) AS pending
 """)
 return dict(await cur.fetchone())
