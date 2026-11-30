import sqlite3
from functools import wraps
import re

from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

from modules.db import get_db, init_db

app = Flask(__name__)
app.secret_key = "change-this-later"

init_db()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["full_name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        confirm = request.form.get("confirm_password", "")

        if not name:
            flash("Please enter your full name.", "error")
            return render_template("register.html")

        error = email_error(email)
        if error:
            flash(error, "error")
            return render_template("register.html")

        error = password_error(password)
        if error:
            flash(error, "error")
            return render_template("register.html")

        if password != confirm:
            flash("The passwords you entered do not match.", "error")
            return render_template("register.html")

        conn = get_db()
        try:
            conn.execute(
                "INSERT INTO users (full_name, email, password_hash) VALUES (?, ?, ?)",
                (name, email, generate_password_hash(password)),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            flash("This email is already registered.", "error")
            return render_template("register.html")
        finally:
            conn.close()

        flash("Registration successful. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def email_error(email):
    """Return an error message if the email is not valid, otherwise None."""
    if not email:
        return "Please enter your email address."
    if len(email) > 254:
        return "The email address is too long."
    if not EMAIL_PATTERN.match(email):
        return "Please enter a valid email address, for example name@example.com."
    if ".." in email:
        return "The email address must not contain consecutive dots."
    return None

def password_error(password):
    """Return an error message if the password is not acceptable, otherwise None."""
    if len(password) < 8:
        return "Your password must contain at least 8 characters."
    if re.search(r"\s", password):
        return "Your password must not contain spaces."
    if not re.search(r"[A-Z]", password):
        return "Your password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Your password must include at least one lowercase letter."
    if not re.search(r"\d", password):
        return "Your password must include at least one number."
    if not re.search(r"[^A-Za-z0-9\s]", password):
        return "Your password must include at least one special character."
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        if email_error(email):
            flash("Please enter a valid email address.", "error")
            return render_template("login.html")

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["name"] = user["full_name"]
            return redirect(url_for("exam"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/exam")
@login_required
def exam():
    """Step 1: consent and system check."""
    session.pop("consented", None)
    return render_template("exam_check.html", name=session["name"])


@app.route("/exam/start", methods=["POST"])
@login_required
def exam_start():
    if request.form.get("consent") != "on":
        flash("You must accept the proctoring terms to continue.", "error")
        return redirect(url_for("exam"))
    session["consented"] = True
    return redirect(url_for("exam_session"))


@app.route("/exam/session")
@login_required
def exam_session():
    """Step 2: the exam itself."""
    if not session.get("consented"):
        return redirect(url_for("exam"))
    return render_template("exam_session.html", name=session["name"])


@app.route("/exam/finish", methods=["POST"])
@login_required
def exam_finish():
    session.pop("consented", None)
    return render_template("exam_done.html", name=session["name"])


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(debug=True)