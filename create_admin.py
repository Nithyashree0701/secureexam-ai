import getpass
import sqlite3

from werkzeug.security import generate_password_hash

from modules.db import get_db, init_db

init_db()
name = input("Admin full name: ").strip()
email = input("Admin email: ").strip().lower()
password = getpass.getpass("Password (at least 10 characters, typing is hidden): ")

if not name or "@" not in email or len(password) < 10:
    raise SystemExit("Invalid details. Nothing was created.")

conn = get_db()
try:
    conn.execute(
        "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, 'admin')",
        (name, email, generate_password_hash(password)),
    )
    print("Admin account created.")
except sqlite3.IntegrityError:
    conn.execute("UPDATE users SET role = 'admin' WHERE email = ?", (email,))
    print("That email already existed, so it was promoted to admin. Its password was not changed.")
conn.commit()
conn.close()