"""
Игровой бот для Telegram-чата: лут, аура, дуэли, казино, кража, магазин, активность.
Установка: pip install aiogram
Запуск:    python bot.py
Перед запуском: вставьте токен в BOT_TOKEN и свой ID в ADMIN_IDS,
в @BotFather отправьте /setprivacy -> Disable.
"""
import asyncio
import logging
import random
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity,
)

# ================= НАСТРОЙКИ =================
BOT_TOKEN = "8012510614:AAGrHF3eZ_xx2_QEWh89Fz9PgLE-fMyTOZQ"
ADMIN_IDS = {5572404492}     # ваш Telegram ID (узнать: @userinfobot)
LOG_CHAT_ID = 0             # id чата для логов, 0 = выключено (для групп начинается с -100)
DB_FILE = "bot.db"
TZ = timezone(timedelta(hours=3))  # Москва; для другого пояса поменяйте hours

# Премиум-эмодзи: (символ-заглушка, custom_emoji_id). Пустой ID = обычный символ.
EMOJI = {
    "coin": ("🪙", ""),
    "aura": ("✨", ""),
    "duel": ("⚔️", ""),
    "win": ("🏆", ""),
}

DAY = 86400
LOOT_MIN, LOOT_MAX = 200, 500
LOOT_AURA = 5
LUCKY_CHANCE = 0.05
DUEL_DEFAULT, DUEL_MIN = 100, 10
DUEL_COOLDOWN = 3600
DUEL_TIMEOUT = 120
DUEL_WIN_AURA, DUEL_LOSE_AURA = 10, 5
BOOST_BONUS = 0.10
SHIELD_PRICE, BOOST_PRICE = 150, 80
CASINO_COOLDOWN, CASINO_WIN = 60, 0.5
STEAL_COOLDOWN, STEAL_CHANCE = 7200, 0.3
STEAL_PERCENT, STEAL_MIN_VICTIM, STEAL_PENALTY = 0.1, 50, 30
ACT_STEP, ACT_REWARD, ACT_DAILY_CAP = 20, 10, 100

RANKS = [(0, "шлёпа"), (100, "мэмчик"), (300, "анонимус"), (700, "сигма"), (1500, "легенда")]
ACHIEVEMENTS = {
    "first_loot": "🎁 Первый лут",
    "wins10": "🏅 10 побед в дуэлях",
    "streak7": "🔥 Серия 7 дней",
    "sigma": "🗿 Ранг «сигма»",
    "talker": "💬 500 сообщений",
}

HELP_TEXT = (
    "Команды:\n"
    "• лут: коины раз в сутки, растёт серия дней\n"
    "• дуэль [ставка]: ответом на сообщение вызвать игрока\n"
    "• передать N: ответом перевести коины\n"
    "• казино N: 50/50\n"
    "• кража: ответом украсть коины (с риском)\n"
    "• профиль (баланс, бал): статистика, ответом — чужой профиль\n"
    "• магазин: щиты и бусты\n"
    "• топ: рейтинг по ауре\n"
    "• актив / актив всего: самые активные в чате\n"
    "• помощь: этот список"
)

# ================= БАЗА ДАННЫХ =================
db = sqlite3.connect(DB_FILE, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    coins INTEGER DEFAULT 0, aura INTEGER DEFAULT 0,
    wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0,
    last_loot INTEGER DEFAULT 0, streak INTEGER DEFAULT 0,
    last_duel INTEGER DEFAULT 0, last_casino INTEGER DEFAULT 0,
    last_steal INTEGER DEFAULT 0, shield INTEGER DEFAULT 0, boost INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS achievements (
    uid INTEGER, code TEXT, PRIMARY KEY (uid, code)
);
CREATE TABLE IF NOT EXISTS activity (
    uid INTEGER, chat_id INTEGER, day TEXT, count INTEGER DEFAULT 0,
    PRIMARY KEY (uid, chat_id, day)
);
""")
db.commit()


def fetch(uid: int) -> dict:
    return dict(db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def get_user(tg) -> dict:
    db.execute("INSERT OR IGNORE INTO users (id, name) VALUES (?, ?)", (tg.id, tg.full_name))
    db.execute("UPDATE users SET name = ? WHERE id = ?", (tg.full_name, tg.id))
    db.commit()
    return fetch(tg.id)


def upd(uid: int, **fields):
    cols = ", ".join(f"{k} = ?" for k in fields)
    db.execute(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), uid))
    db.commit()


def act_inc(uid: int, chat_id: int, day: str) -> int:
    db.execute("""INSERT INTO activity (uid, chat_id, day, count) VALUES (?, ?, ?, 1)
                  ON CONFLICT(uid, chat_id, day) DO UPDATE SET count = count + 1""",
               (uid, chat_id, day))
    db.commit()
    return db.execute("SELECT count FROM activity WHERE uid=? AND chat_id=? AND day=?",
                      (uid, chat_id, day)).fetchone()["count"]


def act_total(uid: int) -> int:
    return db.execute("SELECT COALESCE(SUM(count),0) FROM activity WHERE uid=?",
                      (uid,)).fetchone()[0]


def new_ach(uid: int) -> list[str]:
    u = fetch(uid)
    conds = {
        "first_loot": u["last_loot"] > 0,
        "wins10": u["wins"] >= 10,
        "streak7": u["streak"] >= 7,
        "sigma": u["aura"] >= 700,
        "talker": act_total(uid) >= 500,
    }
    got = []
    for code, ok in conds.items():
        if ok:
            cur = db.execute("INSERT OR IGNORE INTO achievements VALUES (?, ?)", (uid, code))
            if cur.rowcount:
                got.append(f"🏆 Ачивка: {ACHIEVEMENTS[code]}")
    db.commit()
    return got


# ================= ХЕЛПЕРЫ =================
def rank_of(aura: int) -> str:
    name = RANKS[0][1]
    for th, title in RANKS:
        if aura >= th:
            name = title
    return name


def next_rank(aura: int):
    for th, title in RANKS:
        if aura < th:
            return th - aura, title
    return None


def today() -> str:
    return datetime.now(TZ).date().isoformat()


def u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def part(key: str):
    ch, eid = EMOJI[key]
    return (ch, eid) if eid else ch


def compose(*parts, lines=()):
    text, ents = "", []
    for p in parts:
        if isinstance(p, tuple):
            ch, eid = p
            ents.append(MessageEntity(type="custom_emoji", offset=u16(text),
                                      length=u16(ch), custom_emoji_id=eid))
            text += ch
        else:
            text += p
    if lines:
        text += "\n" + "\n".join(lines)
    return text, ents


async def log(text: str):
    if LOG_CHAT_ID:
        try:
            await bot.send_message(LOG_CHAT_ID, text)
        except Exception as e:
            logging.warning("Лог не отправлен: %s", e)


def reply_target(m: Message):
    """Возвращает пользователя из ответа или None, если нельзя играть с ним."""
    if not m.reply_to_message:
        return None
    t = m.reply_to_message.from_user
    if t.is_bot or t.id == m.from_user.id:
        return None
    return t


# ================= КОМАНДЫ =================
async def cmd_help(m: Message, args):
    await m.reply(HELP_TEXT)


async def cmd_loot(m: Message, args):
    u = get_user(m.from_user)
    now = int(time.time())
    left = DAY - (now - u["last_loot"])
    if left > 0:
        h, r = divmod(left, 3600)
        return await m.reply(f"Лут уже забран. Возвращайся через {h} ч {r // 60} мин.")

    streak = u["streak"] + 1 if u["last_loot"] and now - u["last_loot"] < 2 * DAY else 1
    bonus = 1 + min(streak, 7) * 0.1
    gain = int(random.randint(LOOT_MIN, LOOT_MAX) * bonus)
    lucky = random.random() < LUCKY_CHANCE
    if lucky:
        gain *= 3
    aura = u["aura"] + LOOT_AURA
    upd(u["id"], coins=u["coins"] + gain, aura=aura, last_loot=now, streak=streak)

    lines = []
    if lucky:
        lines.append("🍀 Счастливый лут x3!")
    if streak > 1:
        lines.append(f"🔥 Серия: {streak} дн. (бонус +{int((bonus - 1) * 100)}%)")
    lines += new_ach(u["id"])
    text, ents = compose(part("coin"), f" {u['name']} залутал {gain} коинов!\n",
                         part("aura"), f" Аура: {aura} ({rank_of(aura)})", lines=lines)
    await m.reply(text, entities=ents)


async def cmd_duel(m: Message, args):
    if not m.reply_to_message:
        return await m.reply("Ответьте на сообщение противника командой «дуэль».")
    target = reply_target(m)
    if not target:
        return await m.reply("С собой или ботом дуэль не выйдет.")

    stake = DUEL_DEFAULT
    if args:
        if not args[0].isdigit():
            return await m.reply("Ставка должна быть числом, например: дуэль 300")
        stake = int(args[0])
    if stake < DUEL_MIN:
        return await m.reply(f"Минимальная ставка: {DUEL_MIN} коинов.")

    a = get_user(m.from_user)
    b = get_user(target)
    left = DUEL_COOLDOWN - (int(time.time()) - a["last_duel"])
    if left > 0:
        return await m.reply(f"Дуэли доступны через {left // 60} мин.")
    if a["coins"] < stake or b["coins"] < stake:
        return await m.reply(f"У обоих должно быть минимум {stake} коинов на ставку.")

    upd(a["id"], last_duel=int(time.time()))
    cid = uuid.uuid4().hex[:8]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Принять", callback_data=f"duel:acc:{cid}"),
        InlineKeyboardButton(text="Отказаться", callback_data=f"duel:dec:{cid}"),
    ]])
    text, ents = compose(part("duel"),
                         f" {a['name']} вызывает {b['name']} на дуэль на {stake} коинов!\n"
                         f"{b['name']}, жми «Принять». Вызов истечёт через {DUEL_TIMEOUT} сек.")
    sent = await m.reply(text, entities=ents, reply_markup=kb)
    PENDING[cid] = {"a": a["id"], "b": b["id"], "stake": stake, "msg": sent}
    asyncio.create_task(expire_duel(cid))


async def expire_duel(cid: str):
    await asyncio.sleep(DUEL_TIMEOUT)
    ch = PENDING.pop(cid, None)
    if ch:
        try:
            await ch["msg"].edit_text("⌛ Дуэль истекла, противник не ответил.")
        except Exception:
            pass


async def cmd_pay(m: Message, args):
    target = reply_target(m)
    if not target:
        return await m.reply("Ответьте на сообщение игрока: передать 50")
    if not args or not args[0].isdigit() or int(args[0]) <= 0:
        return await m.reply("Укажите сумму, например: передать 50")
    amount = int(args[0])
    s = get_user(m.from_user)
    r = get_user(target)
    if s["coins"] < amount:
        return await m.reply("Не хватает коинов.")
    upd(s["id"], coins=s["coins"] - amount)
    upd(r["id"], coins=r["coins"] + amount)
    await m.reply(f"{s['name']} передал {amount} коинов {r['name']}.")


async def cmd_casino(m: Message, args):
    u = get_user(m.from_user)
    if not args or not args[0].isdigit():
        return await m.reply("Укажите ставку, например: казино 100")
    bet = int(args[0])
    if bet <= 0 or bet > u["coins"]:
        return await m.reply("Ставка должна быть больше 0 и не больше ваших коинов.")
    now = int(time.time())
    left = CASINO_COOLDOWN - (now - u["last_casino"])
    if left > 0:
        return await m.reply(f"Подождите {left} сек.")
    won = random.random() < CASINO_WIN
    coins = u["coins"] + bet if won else u["coins"] - bet
    upd(u["id"], coins=coins, last_casino=now)
    await m.reply(f"🎰 {'Выигрыш! +' if won else 'Проигрыш. -'}{bet}. Баланс: {coins}")


async def cmd_steal(m: Message, args):
    target = reply_target(m)
    if not target:
        return await m.reply("Ответьте на сообщение игрока, у которого хотите украсть.")
    thief = get_user(m.from_user)
    victim = get_user(target)
    left = STEAL_COOLDOWN - (int(time.time()) - thief["last_steal"])
    if left > 0:
        return await m.reply(f"Воришка отдыхает. Попробуйте через {left // 60} мин.")
    if victim["coins"] < STEAL_MIN_VICTIM:
        return await m.reply(f"У {victim['name']} слишком мало коинов.")
    upd(thief["id"], last_steal=int(time.time()))
    if random.random() < STEAL_CHANCE:
        amount = int(victim["coins"] * STEAL_PERCENT)
        upd(victim["id"], coins=victim["coins"] - amount)
        upd(thief["id"], coins=thief["coins"] + amount)
        await m.reply(f"🥷 {thief['name']} украл {amount} коинов у {victim['name']}!")
    else:
        penalty = min(STEAL_PENALTY, thief["coins"])
        upd(thief["id"], coins=thief["coins"] - penalty)
        await m.reply(f"🚓 {thief['name']} попался и заплатил штраф {penalty} коинов.")


async def cmd_profile(m: Message, args):
    src = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    u = get_user(src)
    nxt = next_rank(u["aura"])
    nxt_text = f"До «{nxt[1]}» осталось {nxt[0]} ауры" if nxt else "Максимальный ранг"
    codes = [r["code"] for r in db.execute("SELECT code FROM achievements WHERE uid=?", (u["id"],))]
    ach = ", ".join(ACHIEVEMENTS[c] for c in codes if c in ACHIEVEMENTS) or "пока нет"
    text, ents = compose(part("coin"), f" Коины: {u['coins']}\n",
                         part("aura"), f" Аура: {u['aura']} ({rank_of(u['aura'])})",
                         lines=[nxt_text,
                                f"Побед: {u['wins']}, поражений: {u['losses']}",
                                f"Серия лута: {u['streak']} дн.",
                                f"🛡 Щитов: {u['shield']}, ⚡ Бустов: {u['boost']}",
                                f"Сообщений всего: {act_total(u['id'])}",
                                f"Ачивки: {ach}"])
    await m.reply(text, entities=ents)


async def cmd_top(m: Message, args):
    rows = db.execute("SELECT name, aura FROM users ORDER BY aura DESC LIMIT 10").fetchall()
    if not rows:
        return await m.reply("Пока никто не играл.")
    lines = [f"{i}. {r['name']} — {r['aura']} ({rank_of(r['aura'])})" for i, r in enumerate(rows, 1)]
    await m.reply("Топ по ауре:\n" + "\n".join(lines))


async def cmd_activity(m: Message, args):
    if m.chat.type == "private":
        return await m.reply("Актив считается в групповых чатах.")
    if args and args[0].lower() == "всего":
        rows = db.execute("""SELECT u.name, SUM(a.count) AS total FROM activity a
                             JOIN users u ON u.id = a.uid WHERE a.chat_id = ?
                             GROUP BY a.uid ORDER BY total DESC LIMIT 10""", (m.chat.id,)).fetchall()
        title = "Актив чата за всё время:"
    else:
        rows = db.execute("""SELECT u.name, a.count AS total FROM activity a
                             JOIN users u ON u.id = a.uid WHERE a.chat_id = ? AND a.day = ?
                             ORDER BY total DESC LIMIT 10""", (m.chat.id, today())).fetchall()
        title = "Актив чата за сегодня:"
    if not rows:
        return await m.reply("Сообщений пока нет.")
    lines = [f"{i}. {r['name']} — {r['total']}" for i, r in enumerate(rows, 1)]
    await m.reply(title + "\n" + "\n".join(lines))


async def cmd_shop(m: Message, args):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🛡 Щит — {SHIELD_PRICE}", callback_data="buy:shield")],
        [InlineKeyboardButton(text=f"⚡ Буст — {BOOST_PRICE}", callback_data="buy:boost")],
    ])
    await m.reply("Магазин\n🛡 Щит: аура не теряется при проигрыше (на 1 дуэль).\n"
                  "⚡ Буст: +10% шанса в следующей вызванной вами дуэли.", reply_markup=kb)


async def cmd_give(m: Message, args):
    if m.from_user.id not in ADMIN_IDS:
        return
    target = m.reply_to_message.from_user if m.reply_to_message else None
    if not target or not args or not args[0].lstrip("-").isdigit():
        return await m.reply("Ответьте на сообщение игрока: /give 500")
    amount = int(args[0])
    u = get_user(target)
    upd(u["id"], coins=max(0, u["coins"] + amount))
    await m.reply(f"Выдано {amount} коинов: {u['name']}.")
    await log(f"[админ] {m.from_user.full_name} выдал {amount} коинов {u['name']}")


async def cmd_resetaura(m: Message, args):
    if m.from_user.id not in ADMIN_IDS or not m.reply_to_message:
        return
    u = get_user(m.reply_to_message.from_user)
    upd(u["id"], aura=0)
    await m.reply(f"Аура {u['name']} сброшена.")
    await log(f"[админ] {m.from_user.full_name} сбросил ауру {u['name']}")


async def cmd_stats(m: Message, args):
    if m.from_user.id not in ADMIN_IDS:
        return
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    coins = db.execute("SELECT COALESCE(SUM(coins),0) FROM users").fetchone()[0]
    msgs = db.execute("SELECT COALESCE(SUM(count),0) FROM activity WHERE day=?",
                      (today(),)).fetchone()[0]
    await m.reply(f"Игроков: {users}\nКоинов в обороте: {coins}\nСообщений сегодня: {msgs}")


COMMANDS = {
    "помощь": cmd_help, "help": cmd_help,
    "лут": cmd_loot, "loot": cmd_loot,
    "дуэль": cmd_duel, "duel": cmd_duel,
    "передать": cmd_pay, "pay": cmd_pay,
    "казино": cmd_casino, "casino": cmd_casino,
    "кража": cmd_steal, "steal": cmd_steal,
    "профиль": cmd_profile, "баланс": cmd_profile, "бал": cmd_profile, "profile": cmd_profile,
    "топ": cmd_top, "top": cmd_top,
    "актив": cmd_activity,
    "магазин": cmd_shop, "shop": cmd_shop,
    "give": cmd_give, "resetaura": cmd_resetaura, "stats": cmd_stats,
}

# ================= ОБРАБОТЧИКИ =================
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
PENDING: dict[str, dict] = {}


@dp.message(CommandStart())
async def on_start(m: Message):
    get_user(m.from_user)
    await m.answer(HELP_TEXT)


@dp.message(F.text)
async def on_text(m: Message):
    # Активность: считаем все сообщения в группах
    if m.chat.type in ("group", "supergroup") and not m.from_user.is_bot:
        n = act_inc(m.from_user.id, m.chat.id, today())
        if n <= ACT_DAILY_CAP and n % ACT_STEP == 0:
            u = get_user(m.from_user)
            upd(u["id"], coins=u["coins"] + ACT_REWARD)

    parts = m.text.strip().split()
    if not parts:
        return
    word = parts[0].lower().lstrip("/").split("@")[0]
    handler = COMMANDS.get(word)
    if handler:
        await handler(m, parts[1:])


@dp.callback_query(F.data.startswith("duel:"))
async def on_duel_button(cb: CallbackQuery):
    _, action, cid = cb.data.split(":")
    ch = PENDING.get(cid)
    if not ch:
        return await cb.answer("Дуэль уже неактуальна", show_alert=True)
    uid = cb.from_user.id

    if action == "dec":
        if uid not in (ch["a"], ch["b"]):
            return await cb.answer("Это не твоя дуэль", show_alert=True)
        PENDING.pop(cid, None)
        await cb.message.edit_text("Дуэль отменена.")
        return await cb.answer()

    if uid != ch["b"]:
        return await cb.answer("Принять может только вызванный", show_alert=True)
    PENDING.pop(cid, None)

    stake = ch["stake"]
    a, b = fetch(ch["a"]), fetch(ch["b"])
    if a["coins"] < stake or b["coins"] < stake:
        await cb.message.edit_text("У одного из игроков не хватает коинов на ставку.")
        return await cb.answer()

    boost = a["boost"] > 0
    p = (a["aura"] + 10) / (a["aura"] + b["aura"] + 20)
    if boost:
        p = min(0.95, p + BOOST_BONUS)
        upd(a["id"], boost=a["boost"] - 1)

    a_wins = random.random() < p
    w, l = (a, b) if a_wins else (b, a)
    w_aura = w["aura"] + DUEL_WIN_AURA
    upd(w["id"], coins=w["coins"] + stake, aura=w_aura, wins=w["wins"] + 1)

    notes = []
    fields = {"coins": l["coins"] - stake, "losses": l["losses"] + 1}
    if l["shield"] > 0:
        fields["shield"] = l["shield"] - 1
        notes.append("🛡 Щит защитил ауру проигравшего")
    else:
        fields["aura"] = max(0, l["aura"] - DUEL_LOSE_AURA)
    upd(l["id"], **fields)

    if boost:
        notes.append("⚡ Буст сработал")
    notes += new_ach(w["id"]) + new_ach(l["id"])

    text, ents = compose(part("win"),
                         f" {w['name']} побеждает {l['name']} и забирает {stake} коинов!\n",
                         part("aura"), f" Аура победителя: {w_aura} ({rank_of(w_aura)})",
                         lines=notes)
    await cb.message.edit_text(text, entities=ents)
    await log(f"[дуэль] {w['name']} победил {l['name']}, ставка {stake}")
    await cb.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def on_buy(cb: CallbackQuery):
    key = cb.data.split(":", 1)[1]
    prices = {"shield": SHIELD_PRICE, "boost": BOOST_PRICE}
    if key not in prices:
        return await cb.answer()
    u = get_user(cb.from_user)
    price = prices[key]
    if u["coins"] < price:
        return await cb.answer(f"Не хватает коинов (нужно {price})", show_alert=True)
    upd(u["id"], coins=u["coins"] - price, **{key: u[key] + 1})
    await cb.answer("Куплено!")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())