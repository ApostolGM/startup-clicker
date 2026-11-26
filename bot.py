import os
import time
import sqlite3
import threading
from telebot import TeleBot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from flask import Flask

# ====== НАСТРОЙКИ ======
# Токен берётся из переменной окружения (задаётся в Render, не светится в коде)
TOKEN = os.environ["TOKEN"]
START_CLICK = 1  # сколько даёт один клик в начале

bot = TeleBot(TOKEN)

# База данных лежит рядом со скриптом
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clicker.db")
db_lock = threading.Lock()
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row

# ====== УЛУЧШЕНИЯ (магазин) ======
# cost — цена | click — бонус к клику | income — пассивный доход ₽/мин
UPGRADES = [
    {"key": "coffee",     "name": "☕ Кофеиновая зависимость", "cost": 50,     "click": 1,    "income": 0},
    {"key": "laptop",     "name": "💻 Старый ноутбук",        "cost": 500,    "click": 5,    "income": 0},
    {"key": "freelancer", "name": "🧑‍💻 Фрилансер",            "cost": 1000,   "click": 0,    "income": 10},
    {"key": "garage",     "name": "🏚 Офис в гараже",         "cost": 5000,   "click": 0,    "income": 50},
    {"key": "team",       "name": "👥 Команда из 5 человек",  "cost": 20000,  "click": 0,    "income": 200},
    {"key": "startup",    "name": "🚀 Свой стартап",          "cost": 100000, "click": 0,    "income": 1000},
    {"key": "google",     "name": "🏢 Корпорация «Гугл»",     "cost": 500000, "click": 0,    "income": 5000},
]

# ====== БАЗА ДАННЫХ ======
def init_db():
    with db_lock:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id     INTEGER PRIMARY KEY,
            balance     INTEGER DEFAULT 0,
            click_power INTEGER DEFAULT 1,
            income      INTEGER DEFAULT 0,
            last_seen   INTEGER
        );
        CREATE TABLE IF NOT EXISTS purchases(
            user_id     INTEGER,
            upgrade_key TEXT
        );
        """)

def owned_keys(user_id):
    with db_lock:
        rows = conn.execute("SELECT upgrade_key FROM purchases WHERE user_id=?", (user_id,)).fetchall()
    return {r["upgrade_key"] for r in rows}

def get_user(user_id):
    """Данные игрока + начисление пассивного дохода за время отсутствия."""
    with db_lock:
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row is None:  # новый игрок
            conn.execute("INSERT INTO users (user_id, balance, click_power, income, last_seen) VALUES (?,?,?,?,?)",
                         (user_id, 0, START_CLICK, 0, int(time.time())))
        now = int(time.time())
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        minutes = (now - row["last_seen"]) // 60
        if minutes > 0 and row["income"] > 0:
            conn.execute("UPDATE users SET balance = balance + ?, last_seen = ? WHERE user_id = ?",
                         (int(row["income"] * minutes), now, user_id))
        else:
            conn.execute("UPDATE users SET last_seen = ? WHERE user_id = ?", (now, user_id))
        conn.commit()
        return dict(conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone())

# ====== КЛАВИАТУРА ======
def main_keyboard():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("💰 Заработать", callback_data="earn"),
           InlineKeyboardButton("🛒 Магазин", callback_data="shop"))
    kb.add(InlineKeyboardButton("📊 Статистика", callback_data="stats"))
    return kb

def stats_text(u, owned):
    names = [up["name"] for up in UPGRADES if up["key"] in owned]
    return (f"💼 <b>Твой стартап</b>\n\n"
            f"💰 Баланс: <b>{u['balance']} ₽</b>\n"
            f"👆 За клик: <b>{u['click_power']} ₽</b>\n"
            f"😴 Пассивно: <b>{u['income']} ₽/мин</b>\n\n"
            f"🛠 Куплено: {', '.join(names) if names else 'пока ничего'}")

# ====== ОБРАБОТЧИКИ ======
@bot.message_handler(commands=["start"])
def cmd_start(m):
    get_user(m.from_user.id)
    bot.send_message(
        m.chat.id,
        "Привет, будущий миллионер! 😎\n\n"
        "Кликай «Заработать», копи деньги и прокачивайся от ноутбука на коленках "
        "до собственной корпорации.\n\n"
        "Пассивный доход капает, даже когда ты оффлайн.",
        reply_markup=main_keyboard()
    )

@bot.callback_query_handler(func=lambda c: c.data == "earn")
def on_earn(c):
    u = get_user(c.from_user.id)
    with db_lock:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (u["click_power"], c.from_user.id))
        conn.commit()
    u["balance"] += u["click_power"]
    bot.answer_callback_query(c.id, f"+{u['click_power']} ₽")
    bot.edit_message_text(
        stats_text(u, owned_keys(c.from_user.id)) + "\n\nЖми «💰 Заработать», чтобы работать!",
        c.message.chat.id, c.message.message_id,
        reply_markup=main_keyboard(), parse_mode="HTML")

@bot.callback_query_handler(func=lambda c: c.data == "shop")
def on_shop(c):
    u = get_user(c.from_user.id)
    owned = owned_keys(c.from_user.id)
    kb = InlineKeyboardMarkup()
    for up in UPGRADES:
        if up["key"] in owned:
            continue
        bonus = f"+{up['click']} к клику" if up["click"] else f"+{up['income']} ₽/мин"
        kb.add(InlineKeyboardButton(f"{up['name']} — {up['cost']} ₽ ({bonus})", callback_data=f"buy:{up['key']}"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="back"))
    bot.edit_message_text(f"🛒 <b>Магазин</b>\n💰 Баланс: {u['balance']} ₽",
                          c.message.chat.id, c.message.message_id,
                          reply_markup=kb, parse_mode="HTML")

@bot.callback_query_handler(func=lambda c: c.data.startswith("buy:"))
def on_buy(c):
    key = c.data.split(":")[1]
    up = next((x for x in UPGRADES if x["key"] == key), None)
    if up is None:
        return
    user_id = c.from_user.id
    u = get_user(user_id)
    if key in owned_keys(user_id):
        bot.answer_callback_query(c.id, "Уже куплено")
        return
    if u["balance"] < up["cost"]:
        bot.answer_callback_query(c.id, "Не хватает денег 😢")
        return
    with db_lock:
        conn.execute("UPDATE users SET balance = balance - ?, click_power = click_power + ?, income = income + ? WHERE user_id=?",
                     (up["cost"], up["click"], up["income"], user_id))
        conn.execute("INSERT INTO purchases (user_id, upgrade_key) VALUES (?,?)", (user_id, key))
        conn.commit()
    bot.answer_callback_query(c.id, f"Куплено: {up['name']} 🎉")
    on_shop(c)  # обновляем экран магазина

@bot.callback_query_handler(func=lambda c: c.data in ("back", "stats"))
def on_back_stats(c):
    u = get_user(c.from_user.id)
    bot.edit_message_text(stats_text(u, owned_keys(c.from_user.id)),
                          c.message.chat.id, c.message.message_id,
                          reply_markup=main_keyboard(), parse_mode="HTML")

# ====== FLASK-СЕРВЕР (пульс для Render и UptimeRobot) ======
app = Flask(__name__)

@app.route("/")
def home():
    return "Бот жив!"

def run_web():
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))

# ====== ЗАПУСК ======
if __name__ == "__main__":
    init_db()
    threading.Thread(target=run_web, daemon=True).start()
    print("Бот запущен!")
    bot.infinity_polling(skip_pending=True)
