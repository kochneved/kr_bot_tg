# database.py
import sqlite3
import os

# Указываем, что файл базы данных будет лежать в той же папке
DB_PATH = 'bot_users.db'

def get_connection():
    """Подключается к базе данных."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Создает таблицы в базе, если их нет."""
    if os.path.exists(DB_PATH):
        return # База уже создана
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS update_last_seen_on_insert
        AFTER INSERT ON users
        FOR EACH ROW
        BEGIN
            UPDATE users SET last_seen = CURRENT_TIMESTAMP WHERE user_id = NEW.user_id;
        END;
    """)
    conn.commit()
    conn.close()
    print("База данных для бота успешно создана.")

def add_or_update_user(user_id: int, username: str, first_name: str):
    """Добавляет нового пользователя или обновляет дату последнего визита."""
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO users (user_id, username, first_name, last_seen) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
        (user_id, username, first_name)
    )
    conn.commit()
    conn.close()

def count_total_users():
    """Считает общее количество пользователей в базе."""
    conn = get_connection()
    count = conn.execute("SELECT COUNT(user_id) FROM users").fetchone()[0]
    conn.close()
    return count
