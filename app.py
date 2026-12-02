import csv
import io
import random
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
import os
from dotenv import load_dotenv


from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect

import cv2
from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from modules import audio, deepfake, face_auth, objects, risk
from modules.db import get_db, init_db
load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY")
if not app.secret_key:
    raise RuntimeError("SECRET_KEY is not set. Copy .env.example to .env and set a value.")

app.config.update(
    MAX_CONTENT_LENGTH=3 * 1024 * 1024,          # reject uploads over 3 MB
    SESSION_COOKIE_HTTPONLY=True,                # JavaScript cannot read the session cookie
    SESSION_COOKIE_SAMESITE="Lax",               # not sent on cross-site form posts
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",   # set to 1 when you use HTTPS
    WTF_CSRF_TIME_LIMIT=None,                    # token lasts as long as the session, so long exams work
)

csrf = CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")   # no default limits

BASE_DIR = Path(__file__).resolve().parent
EVIDENCE_DIR = BASE_DIR / "evidence"

# violation type -> severity points
VIOLATIONS = {
    "NO_FACE": 2,
    "MULTIPLE_FACES": 3,
    "LOOKING_AWAY": 1,
    "LOOKING_DOWN": 1,
    "GAZE_OFF_SCREEN": 1,
    "TAB_SWITCH": 2,
    "WINDOW_BLUR": 1,
    "FULLSCREEN_EXIT": 2,
    "COPY_PASTE": 1,
    "RIGHT_CLICK": 1,
    "DEVTOOLS_SHORTCUT": 1,
    "PHONE_DETECTED": 3,
    "BOOK_DETECTED": 2,
    "SECOND_SCREEN": 2,
    "EXTRA_PERSON": 3,
    "LOUD_NOISE": 1,
    "SPEECH_DETECTED": 2,
    "MULTIPLE_VOICES": 3,
    "DEEPFAKE_SUSPECTED": 3,
}
CHALLENGES = ["BLINK", "TURN_LEFT", "TURN_RIGHT"]

DT_FORMAT = "%Y-%m-%dT%H:%M"      # format of the browser's datetime-local input

EXAM_PILLS = {
    "open": ("Open now", "ok"),
    "inprogress": ("In progress", "warn"),
    "upcoming": ("Upcoming", "wait"),
    "closed": ("Closed", "bad"),
    "completed": ("Completed", "ok"),
}

STATUS_LABELS = {
    "pending": "Pending review",
    "cleared": "Cleared",
    "confirmed": "Misconduct confirmed",
    "followup": "Needs follow-up",
}

init_db()
@app.errorhandler(CSRFError)
def csrf_failed(error):
    if request.path.startswith(("/api/", "/admin/api/")):
        return jsonify(ok=False, message="Your session expired. Please reload the page."), 400
    flash("Your session expired or the form was not valid. Please try again.", "error")
    return redirect(request.referrer or url_for("home"))


@app.errorhandler(429)
def too_many_requests(error):
    if request.path.startswith(("/api/", "/admin/api/")):
        return jsonify(ok=False, message="Too many requests."), 429
    flash("Too many attempts. Please wait a few minutes and try again.", "error")
    return redirect(request.path)


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(self), fullscreen=(self)")
    return response

# ---------------------------------------------------------------- access control
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------- validation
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


# ---------------------------------------------------------------- date and exam helpers
def now_local():
    return datetime.now().replace(microsecond=0)


def parse_dt(value):
    return datetime.fromisoformat(value)


def pretty(value):
    try:
        return parse_dt(value).strftime("%d %b %Y, %I:%M %p")
    except (TypeError, ValueError):
        return value or ""


@app.template_filter("fmt_dt")
def fmt_dt(value):
    return pretty(value)


@app.template_filter("status_label")
def status_label(value):
    return STATUS_LABELS.get(value, value)


@app.template_filter("type_label")
def type_label(value):
    return value.replace("_", " ").title()


def exam_status(exam, attempt, now):
    if attempt and attempt["submitted"]:
        return "completed"
    if attempt:
        return "inprogress"
    if now < parse_dt(exam["start_time"]):
        return "upcoming"
    if now > parse_dt(exam["end_time"]):
        return "closed"
    return "open"


def grade_attempt(conn, attempt_id):
    """Score an attempt on the server and mark it submitted. Safe to call twice."""
    attempt = conn.execute(
        "SELECT exam_id, submitted FROM exam_attempts WHERE id = ?", (attempt_id,)
    ).fetchone()
    if attempt is None or attempt["exam_id"] is None or attempt["submitted"]:
        return
    rows = conn.execute("""
        SELECT q.marks, q.negative, q.correct, a.selected
        FROM questions q
        LEFT JOIN answers a ON a.question_id = q.id AND a.attempt_id = ?
        WHERE q.exam_id = ?
    """, (attempt_id, attempt["exam_id"])).fetchall()

    score = total = 0.0
    for r in rows:
        total += r["marks"]
        if r["selected"]:
            score += r["marks"] if r["selected"] == r["correct"] else -r["negative"]
    conn.execute(
        "UPDATE exam_attempts SET submitted = 1, score = ?, total_marks = ?, "
        "ended_at = COALESCE(ended_at, CURRENT_TIMESTAMP) WHERE id = ?",
        (round(score, 2), total, attempt_id),
    )


def finalize_overdue(conn):
    """Auto-submit attempts whose time has run out (for example, the browser was closed)."""
    now = now_local().isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT id FROM exam_attempts WHERE submitted = 0 AND exam_id IS NOT NULL "
        "AND deadline IS NOT NULL AND deadline < ?", (now,)
    ).fetchall()
    for r in rows:
        grade_attempt(conn, r["id"])
    conn.commit()

def result_hidden(attempt):
    """Score and answers are withheld while an integrity review is open or misconduct is confirmed."""
    return attempt["review_status"] == "confirmed" or (
        attempt["suspended"] and attempt["review_status"] == "pending")


def answers_released(exam, now):
    return bool(exam["show_answers"]) or now > parse_dt(exam["end_time"])

# ---------------------------------------------------------------- public and auth pages
@app.route("/")
def home():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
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


def login_email_key():
    return request.form.get("email", "").strip().lower() or get_remote_address()


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per 5 minutes", methods=["POST"], deduct_when=lambda r: r.status_code == 200)
@limiter.limit("5 per 15 minutes", methods=["POST"], key_func=login_email_key,
               deduct_when=lambda r: r.status_code == 200)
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
            session.clear()                      # new session on login, which prevents session fixation
            session["user_id"] = user["id"]
            session["name"] = user["full_name"]
            session["role"] = user["role"]
            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            return redirect(url_for("student_dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


# ---------------------------------------------------------------- student dashboard
@app.route("/student")
@login_required
def student_dashboard():
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))

    conn = get_db()
    finalize_overdue(conn)
    exams = conn.execute("""
        SELECT e.*,
               (SELECT COUNT(*) FROM questions q WHERE q.exam_id = e.id) AS qcount,
               (SELECT COALESCE(SUM(marks), 0) FROM questions q WHERE q.exam_id = e.id) AS total_marks
        FROM exams e WHERE e.published = 1 ORDER BY e.start_time DESC
    """).fetchall()
    attempts = conn.execute(
        "SELECT * FROM exam_attempts WHERE user_id = ? AND exam_id IS NOT NULL ORDER BY id",
        (session["user_id"],),
    ).fetchall()
    result_rows = conn.execute("""
        SELECT a.id, a.score, a.total_marks, a.suspended, a.review_status,
               datetime(a.started_at, 'localtime') AS started,
               e.title, e.show_answers, e.end_time
        FROM exam_attempts a JOIN exams e ON e.id = a.exam_id
        WHERE a.user_id = ? AND a.submitted = 1 ORDER BY a.id DESC
    """, (session["user_id"],)).fetchall()
    conn.close()

    latest = {a["exam_id"]: a for a in attempts}
    now = now_local()
    cards = [{**dict(e), "status": exam_status(e, latest.get(e["id"]), now)} for e in exams]

    results = []
    for r in result_rows:
        d = dict(r)
        d["hidden"] = result_hidden(r)
        d["can_review"] = (not d["hidden"]) and answers_released(r, now)
        d["percent"] = round(100 * r["score"] / r["total_marks"], 1) if r["total_marks"] else 0
        results.append(d)

    shown = [r["percent"] for r in results if not r["hidden"]]
    stats = {
        "open": sum(1 for c in cards if c["status"] in ("open", "inprogress")),
        "upcoming": sum(1 for c in cards if c["status"] == "upcoming"),
        "completed": len(results),
        "average": round(sum(shown) / len(shown), 1) if shown else None,
    }
    return render_template("student_dashboard.html", name=session["name"], cards=cards,
                           results=results, stats=stats, pills=EXAM_PILLS)


@app.route("/exam/select/<int:exam_id>")
@login_required
def exam_select(exam_id):
    if session.get("role") == "admin":
        abort(403)
    conn = get_db()
    finalize_overdue(conn)
    exam_row = conn.execute("SELECT * FROM exams WHERE id = ? AND published = 1", (exam_id,)).fetchone()
    if exam_row is None:
        conn.close()
        abort(404)
    attempt = conn.execute(
        "SELECT * FROM exam_attempts WHERE user_id = ? AND exam_id = ? ORDER BY id DESC LIMIT 1",
        (session["user_id"], exam_id),
    ).fetchone()
    qcount = conn.execute("SELECT COUNT(*) FROM questions WHERE exam_id = ?", (exam_id,)).fetchone()[0]
    conn.close()

    status = exam_status(exam_row, attempt, now_local())
    message = None
    if status == "completed":
        message = "You have already completed this exam."
    elif status == "upcoming":
        message = "This exam opens on " + pretty(exam_row["start_time"]) + "."
    elif status == "closed":
        message = "This exam closed on " + pretty(exam_row["end_time"]) + "."
    elif qcount == 0:
        message = "This exam has no questions yet."
    if message:
        flash(message, "error")
        return redirect(url_for("student_dashboard"))

    session["exam_id"] = exam_id
    return redirect(url_for("exam"))

@app.route("/student/result/<int:attempt_id>")
@login_required
def student_review(attempt_id):
    if session.get("role") == "admin":
        abort(403)
    conn = get_db()
    finalize_overdue(conn)
    attempt = conn.execute("""
        SELECT a.*, e.title, e.show_answers, e.end_time
        FROM exam_attempts a JOIN exams e ON e.id = a.exam_id
        WHERE a.id = ? AND a.user_id = ? AND a.submitted = 1
    """, (attempt_id, session["user_id"])).fetchone()
    if attempt is None:
        conn.close()
        abort(404)

    if result_hidden(attempt):
        conn.close()
        flash("Your result is under administrator review.", "error")
        return redirect(url_for("student_dashboard"))
    if not answers_released(attempt, now_local()):
        conn.close()
        flash("Answers will be available after the exam closes on " + pretty(attempt["end_time"]) + ".", "error")
        return redirect(url_for("student_dashboard"))

    rows = conn.execute("""
        SELECT q.text, q.option_a, q.option_b, q.option_c, q.option_d,
               q.correct, q.marks, q.negative, a.selected
        FROM questions q
        LEFT JOIN answers a ON a.question_id = q.id AND a.attempt_id = ?
        WHERE q.exam_id = ? ORDER BY q.position, q.id
    """, (attempt_id, attempt["exam_id"])).fetchall()
    conn.close()

    items = []
    counts = {"correct": 0, "wrong": 0, "skipped": 0}
    for q in rows:
        if not q["selected"]:
            status, awarded = "skipped", 0
        elif q["selected"] == q["correct"]:
            status, awarded = "correct", q["marks"]
        else:
            status, awarded = "wrong", (-q["negative"] if q["negative"] else 0)
        counts[status] += 1
        items.append({
            "text": q["text"], "status": status, "awarded": awarded,
            "correct": q["correct"], "selected": q["selected"],
            "options": [("a", q["option_a"]), ("b", q["option_b"]), ("c", q["option_c"]), ("d", q["option_d"])],
        })

    percent = round(100 * attempt["score"] / attempt["total_marks"], 1) if attempt["total_marks"] else 0
    return render_template("student_review.html", attempt=attempt, items=items,
                           counts=counts, percent=percent)

# ---------------------------------------------------------------- exam flow
@app.route("/exam")
@login_required
def exam():
    """Step 1: face check, consent and system check for the selected exam."""
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))
    exam_id = session.get("exam_id")
    if not exam_id:
        return redirect(url_for("student_dashboard"))

    conn = get_db()
    row = conn.execute("SELECT face_embedding FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    exam_row = conn.execute(
        "SELECT id, title, duration_minutes FROM exams WHERE id = ? AND published = 1", (exam_id,)
    ).fetchone()
    conn.close()

    if row is None:
        session.clear()
        return redirect(url_for("login"))
    if exam_row is None:
        session.pop("exam_id", None)
        return redirect(url_for("student_dashboard"))
    if row["face_embedding"] is None:
        return redirect(url_for("face_enroll_page"))

    for key in ("consented", "face_verified", "attempt_id", "liveness"):
        session.pop(key, None)
    return render_template("exam_check.html", name=session["name"], exam=exam_row)


@app.route("/exam/start", methods=["POST"])
@login_required
def exam_start():
    if not session.get("face_verified"):
        flash("Please verify your face before starting the exam.", "error")
        return redirect(url_for("exam"))
    if request.form.get("consent") != "on":
        flash("You must accept the proctoring terms to continue.", "error")
        return redirect(url_for("exam"))
    session["consented"] = True
    return redirect(url_for("exam_session"))


@app.route("/exam/session")
@login_required
def exam_session():
    """Step 2: the exam itself."""
    if not session.get("consented") or not session.get("face_verified"):
        return redirect(url_for("exam"))
    exam_id = session.get("exam_id")
    if not exam_id:
        return redirect(url_for("student_dashboard"))

    conn = get_db()
    finalize_overdue(conn)
    exam_row = conn.execute("SELECT * FROM exams WHERE id = ? AND published = 1", (exam_id,)).fetchone()
    if exam_row is None:
        conn.close()
        return redirect(url_for("student_dashboard"))

    attempt = conn.execute(
        "SELECT * FROM exam_attempts WHERE user_id = ? AND exam_id = ? ORDER BY id DESC LIMIT 1",
        (session["user_id"], exam_id),
    ).fetchone()
    now = now_local()
    status = exam_status(exam_row, attempt, now)

    if status in ("completed", "upcoming", "closed"):
        conn.close()
        flash("This exam is not available to start.", "error")
        return redirect(url_for("student_dashboard"))

    if attempt is None:     # first start: the deadline is fixed now and kept on the server
        deadline = min(now + timedelta(minutes=exam_row["duration_minutes"]), parse_dt(exam_row["end_time"]))
        cur = conn.execute(
            "INSERT INTO exam_attempts (user_id, exam_id, deadline) VALUES (?, ?, ?)",
            (session["user_id"], exam_id, deadline.isoformat(timespec="seconds")),
        )
        conn.commit()
        attempt_id = cur.lastrowid
    else:                   # resuming after a refresh
        attempt_id = attempt["id"]
        deadline = parse_dt(attempt["deadline"])

    questions = conn.execute(
        "SELECT id, text, option_a, option_b, option_c, option_d, marks, negative "
        "FROM questions WHERE exam_id = ? ORDER BY position, id", (exam_id,)
    ).fetchall()
    saved = conn.execute(
        "SELECT question_id, selected, marked FROM answers WHERE attempt_id = ?", (attempt_id,)
    ).fetchall()
    conn.close()

    session["attempt_id"] = attempt_id
    payload = {
        "remaining": max(0, int((deadline - now_local()).total_seconds())),
        "questions": [{
            "id": q["id"], "text": q["text"], "marks": q["marks"], "negative": q["negative"],
            "options": [["a", q["option_a"]], ["b", q["option_b"]], ["c", q["option_c"]], ["d", q["option_d"]]],
        } for q in questions],
        "answers": {str(r["question_id"]): {"selected": r["selected"], "marked": bool(r["marked"])} for r in saved},
    }
    return render_template("exam_session.html", name=session["name"], exam=exam_row, data=payload)


@app.route("/exam/finish", methods=["POST"])
@login_required
def exam_finish():
    attempt_id = session.pop("attempt_id", None)
    suspended = False
    if attempt_id:
        conn = get_db()
        owned = conn.execute(
            "SELECT suspended FROM exam_attempts WHERE id = ? AND user_id = ?",
            (attempt_id, session["user_id"]),
        ).fetchone()
        if owned:
            suspended = bool(owned["suspended"])
            grade_attempt(conn, attempt_id)
            conn.commit()
        conn.close()
    for key in ("consented", "face_verified", "exam_id"):
        session.pop(key, None)
    return render_template("exam_done.html", name=session["name"], suspended=suspended)


@app.route("/api/exam/answer", methods=["POST"])
@login_required
def api_exam_answer():
    attempt_id = session.get("attempt_id")
    if not attempt_id:
        return jsonify(ok=False, message="No active exam."), 400

    data = request.get_json(silent=True) or {}
    try:
        question_id = int(data.get("question_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, message="Invalid question."), 400
    selected = data.get("selected")
    if selected not in (None, "a", "b", "c", "d"):
        return jsonify(ok=False, message="Invalid answer."), 400
    marked = 1 if data.get("marked") else 0

    conn = get_db()
    attempt = conn.execute(
        "SELECT exam_id, deadline, submitted FROM exam_attempts WHERE id = ? AND user_id = ?",
        (attempt_id, session["user_id"]),
    ).fetchone()
    if (attempt is None or attempt["submitted"]
            or now_local() > parse_dt(attempt["deadline"]) + timedelta(seconds=5)):
        conn.close()
        return jsonify(ok=False, message="The exam time is over. Your answer was not saved."), 403

    valid = conn.execute("SELECT 1 FROM questions WHERE id = ? AND exam_id = ?",
                         (question_id, attempt["exam_id"])).fetchone()
    if not valid:
        conn.close()
        return jsonify(ok=False, message="Invalid question."), 400

    conn.execute("""
        INSERT INTO answers (attempt_id, question_id, selected, marked) VALUES (?, ?, ?, ?)
        ON CONFLICT(attempt_id, question_id)
        DO UPDATE SET selected = excluded.selected, marked = excluded.marked
    """, (attempt_id, question_id, selected, marked))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


# ---------------------------------------------------------------- face and liveness
@app.route("/face/enroll")
@login_required
def face_enroll_page():
    conn = get_db()
    row = conn.execute("SELECT face_embedding FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    if row and row["face_embedding"] is not None:
        return redirect(url_for("exam"))
    return render_template("face_enroll.html", name=session["name"])


@app.route("/api/face/enroll", methods=["POST"])
@login_required
def api_face_enroll():
    conn = get_db()
    row = conn.execute("SELECT face_embedding FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    if row is None or row["face_embedding"] is not None:
        conn.close()
        return jsonify(ok=False, message="Face is already enrolled."), 403

    data = request.get_json(silent=True) or {}
    image = face_auth.decode_image(data.get("image", ""))
    if image is None:
        conn.close()
        return jsonify(ok=False, message="The image could not be read."), 400

    embedding, error = face_auth.get_embedding(image)
    if error:
        conn.close()
        return jsonify(ok=False, message=error)

    conn.execute("UPDATE users SET face_embedding = ? WHERE id = ?",
                 (face_auth.to_bytes(embedding), session["user_id"]))
    conn.commit()
    conn.close()
    return jsonify(ok=True, message="Face enrolled successfully.")


@app.route("/api/liveness/start", methods=["POST"])
@login_required
def api_liveness_start():
    steps = CHALLENGES[:]
    random.shuffle(steps)
    session.pop("face_verified", None)
    session["liveness"] = {"nonce": secrets.token_hex(8), "steps": steps, "started": time.time()}
    return jsonify(ok=True, steps=steps, nonce=session["liveness"]["nonce"])


@app.route("/api/liveness/complete", methods=["POST"])
@login_required
def api_liveness_complete():
    data = request.get_json(silent=True) or {}
    state = session.pop("liveness", None)      # one use only
    session.pop("face_verified", None)

    if not state or data.get("nonce") != state["nonce"]:
        return jsonify(ok=False, message="The liveness session expired. Please try again."), 400
    if data.get("steps") != state["steps"]:
        return jsonify(ok=False, message="The liveness challenges were not completed.")

    elapsed = time.time() - state["started"]
    if elapsed < 3 or elapsed > 120:
        return jsonify(ok=False, message="The liveness check timed out. Please try again.")

    conn = get_db()
    row = conn.execute("SELECT face_embedding FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    if row is None or row["face_embedding"] is None:
        return jsonify(ok=False, message="No enrolled face found."), 400

    image = face_auth.decode_image(data.get("image", ""))
    if image is None:
        return jsonify(ok=False, message="The image could not be read."), 400

    embedding, error = face_auth.get_embedding(image)
    if error:
        return jsonify(ok=False, message=error)

    score = face_auth.similarity(embedding, face_auth.from_bytes(row["face_embedding"]))
    if score < face_auth.MATCH_THRESHOLD:
        return jsonify(ok=False, message="Face does not match the registered candidate.")

    session["face_verified"] = True
    return jsonify(ok=True, message="Identity and liveness verified.")


# ---------------------------------------------------------------- monitoring APIs
@app.route("/api/violation", methods=["POST"])
@login_required
def api_violation():
    attempt_id = session.get("attempt_id")
    if not attempt_id:
        return jsonify(ok=False, message="No active exam."), 400

    data = request.get_json(silent=True) or {}
    vtype = data.get("type", "")
    if vtype not in VIOLATIONS:
        return jsonify(ok=False, message="Unknown violation type."), 400

    conn = get_db()
    attempt = conn.execute(
        "SELECT submitted, suspended FROM exam_attempts WHERE id = ? AND user_id = ?",
        (attempt_id, session["user_id"]),
    ).fetchone()
    if attempt is None:
        conn.close()
        return jsonify(ok=False, message="No active exam."), 400

    if attempt["submitted"]:          # the exam has already ended, so record nothing more
        total = conn.execute("SELECT COUNT(*) FROM violations WHERE attempt_id = ?", (attempt_id,)).fetchone()[0]
        conn.close()
        return jsonify(ok=True, total=total, stage=3 if attempt["suspended"] else 0,
                       suspend=bool(attempt["suspended"]))

    evidence_path = None
    image = face_auth.decode_image(data.get("image", ""))
    if image is not None:
        folder = EVIDENCE_DIR / f"attempt_{attempt_id}"
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{int(time.time() * 1000)}_{vtype}.jpg"
        cv2.imwrite(str(folder / filename), image)
        evidence_path = f"attempt_{attempt_id}/{filename}"

    conn.execute(
        "INSERT INTO violations (attempt_id, user_id, type, severity, evidence_path) VALUES (?, ?, ?, ?, ?)",
        (attempt_id, session["user_id"], vtype, VIOLATIONS[vtype], evidence_path),
    )
    rows = conn.execute(
        "SELECT type, severity FROM violations WHERE attempt_id = ?", (attempt_id,)
    ).fetchall()
    summary = risk.calculate([(r["type"], r["severity"]) for r in rows])
    stage = risk.stage(summary["score"])
    suspend = stage == 3

    if suspend:
        conn.execute("UPDATE exam_attempts SET suspended = 1 WHERE id = ?", (attempt_id,))
        grade_attempt(conn, attempt_id)      # ends and scores the attempt on the server now
    conn.commit()
    conn.close()

    # The candidate learns the warning stage, never the score itself.
    return jsonify(ok=True, total=len(rows), stage=stage, suspend=suspend)


@app.route("/api/detect", methods=["POST"])
@login_required
def api_detect():
    if not session.get("attempt_id"):
        return jsonify(ok=False, message="No active exam."), 400

    data = request.get_json(silent=True) or {}
    image = face_auth.decode_image(data.get("image", ""))
    if image is None:
        return jsonify(ok=False, message="The image could not be read."), 400

    return jsonify(ok=True, detections=objects.detect(image))


@app.route("/api/audio/analyze", methods=["POST"])
@login_required
def api_audio_analyze():
    if not session.get("attempt_id"):
        return jsonify(ok=False, message="No active exam."), 400

    wav = request.get_data()
    if len(wav) < 44 or len(wav) > 1_000_000:
        return jsonify(ok=False, message="Invalid audio."), 400

    try:
        result = audio.analyze(wav)
    except Exception:
        return jsonify(ok=False, message="Audio could not be analysed."), 400
    return jsonify(ok=True, **result)


@app.route("/api/deepfake", methods=["POST"])
@login_required
def api_deepfake():
    if not session.get("attempt_id"):
        return jsonify(ok=False, message="No active exam."), 400

    data = request.get_json(silent=True) or {}
    image = face_auth.decode_image(data.get("image", ""))
    if image is None:
        return jsonify(ok=False, message="The image could not be read."), 400

    try:
        value = deepfake.score(image)
    except Exception:
        return jsonify(ok=False, message="Deepfake check unavailable."), 500

    if value is None:
        return jsonify(ok=True, checked=False)
    # score is included for testing only; remove it from the final version
    return jsonify(ok=True, checked=True, suspicious=value >= deepfake.THRESHOLD, score=value)

def combined(attempt, summary):
    """Final score and suggested decision, or None if the attempt has no exam marks."""
    if attempt["score"] is None or not attempt["total_marks"]:
        return None
    percent = round(100 * attempt["score"] / attempt["total_marks"], 1)
    result = risk.final_score(percent, summary["score"])
    result["suggested"] = risk.suggest(result["final"], summary["level"])
    return result

# ---------------------------------------------------------------- admin: attempts and review
def build_attempt_rows():
    conn = get_db()
    finalize_overdue(conn)
    attempts = conn.execute("""
        SELECT a.id, a.suspended, a.review_status, a.score, a.total_marks,
               datetime(a.started_at, 'localtime') AS started,
               CAST((julianday(a.ended_at) - julianday(a.started_at)) * 1440 AS INTEGER) AS minutes,
               u.full_name, u.email, e.title AS exam_title
        FROM exam_attempts a
        JOIN users u ON u.id = a.user_id
        LEFT JOIN exams e ON e.id = a.exam_id
        ORDER BY a.id DESC
    """).fetchall()
    violations = conn.execute("SELECT attempt_id, type, severity FROM violations").fetchall()
    conn.close()

    grouped = {}
    for v in violations:
        grouped.setdefault(v["attempt_id"], []).append((v["type"], v["severity"]))

    rows = []
    for a in attempts:
        items = grouped.get(a["id"], [])
        summary = risk.calculate(items)
        f = combined(a, summary)
        rows.append({**dict(a), "violations": len(items), "risk": summary["score"], "level": summary["level"],
                     "final": f["final"] if f else None,
                     "suggested": f["suggested"] if f else None})
    return rows

def load_attempt(attempt_id):
    conn = get_db()
    attempt = conn.execute("""
        SELECT a.*, datetime(a.started_at, 'localtime') AS started,
               datetime(a.ended_at, 'localtime') AS ended,
               u.full_name, u.email, e.title AS exam_title
        FROM exam_attempts a
        JOIN users u ON u.id = a.user_id
        LEFT JOIN exams e ON e.id = a.exam_id
        WHERE a.id = ?
    """, (attempt_id,)).fetchone()
    if attempt is None:
        conn.close()
        abort(404)
    violations = conn.execute("""
        SELECT id, type, severity, evidence_path, datetime(created_at, 'localtime') AS at
        FROM violations WHERE attempt_id = ? ORDER BY id
    """, (attempt_id,)).fetchall()
    conn.close()
    summary = risk.calculate([(v["type"], v["severity"]) for v in violations])
    return attempt, violations, summary


def answer_review(attempt):
    """Every question with the candidate's answer and the correct one (for administrators)."""
    counts = {"correct": 0, "wrong": 0, "skipped": 0}
    if attempt["exam_id"] is None:
        return [], counts

    conn = get_db()
    rows = conn.execute("""
        SELECT q.text, q.option_a, q.option_b, q.option_c, q.option_d,
               q.correct, q.marks, q.negative, a.selected
        FROM questions q
        LEFT JOIN answers a ON a.question_id = q.id AND a.attempt_id = ?
        WHERE q.exam_id = ? ORDER BY q.position, q.id
    """, (attempt["id"], attempt["exam_id"])).fetchall()
    conn.close()

    items = []
    for q in rows:
        if not q["selected"]:
            status, awarded = "skipped", 0
        elif q["selected"] == q["correct"]:
            status, awarded = "correct", q["marks"]
        else:
            status, awarded = "wrong", (-q["negative"] if q["negative"] else 0)
        counts[status] += 1
        items.append({
            "text": q["text"], "status": status, "awarded": awarded,
            "correct": q["correct"], "selected": q["selected"],
            "options": [("a", q["option_a"]), ("b", q["option_b"]),
                        ("c", q["option_c"]), ("d", q["option_d"])],
        })
    return items, counts


@app.route("/admin")
@admin_required
def admin_dashboard():
    rows = build_attempt_rows()
    stats = {
        "total": len(rows),
        "high": sum(1 for r in rows if r["level"] == "High"),
        "pending": sum(1 for r in rows if r["review_status"] == "pending"),
        "suspended": sum(1 for r in rows if r["suspended"]),
    }
    level = request.args.get("level", "")
    if level in ("Low", "Medium", "High"):
        rows = [r for r in rows if r["level"] == level]
    sort = request.args.get("sort")
    if sort == "risk":
        rows.sort(key=lambda r: -r["risk"])
    elif sort == "final":
        rows.sort(key=lambda r: (r["final"] is None, r["final"] if r["final"] is not None else 0))
    return render_template("admin_dashboard.html", rows=rows, stats=stats, level=level)


@app.route("/admin/attempt/<int:attempt_id>")
@admin_required
def admin_attempt(attempt_id):
    attempt, violations, summary = load_attempt(attempt_id)
    items, counts = answer_review(attempt)
    return render_template("admin_attempt.html", attempt=attempt, violations=violations,
                           summary=summary, statuses=STATUS_LABELS, cap=risk.CAP_PER_TYPE,
                           items=items, counts=counts, final=combined(attempt, summary),
                           per_point=risk.PENALTY_PER_POINT, max_penalty=risk.MAX_PENALTY)


@app.route("/admin/attempt/<int:attempt_id>/report")
@admin_required
def admin_report(attempt_id):
    attempt, violations, summary = load_attempt(attempt_id)
    items, counts = answer_review(attempt)
    return render_template("admin_report.html", attempt=attempt, violations=violations,
                           summary=summary, cap=risk.CAP_PER_TYPE,
                           items=items, counts=counts, final=combined(attempt, summary),
                           per_point=risk.PENALTY_PER_POINT, max_penalty=risk.MAX_PENALTY)


@app.route("/admin/attempt/<int:attempt_id>/review", methods=["POST"])
@admin_required
def admin_review(attempt_id):
    decision = request.form.get("decision", "")
    if decision not in STATUS_LABELS:
        abort(400)
    note = request.form.get("note", "").strip()[:1000]

    attempt, violations, summary = load_attempt(attempt_id)
    f = combined(attempt, summary)

    conn = get_db()
    conn.execute(
        "UPDATE exam_attempts SET review_status = ?, review_note = ?, reviewed_by = ?, "
        "reviewed_at = CURRENT_TIMESTAMP, final_score = ? WHERE id = ?",
        (decision, note, session["user_id"], f["final"] if f else None, attempt_id),
    )
    conn.commit()
    conn.close()
    flash("Decision saved.", "success")
    return redirect(url_for("admin_attempt", attempt_id=attempt_id))


@app.route("/admin/evidence/<path:filename>")
@admin_required
def admin_evidence(filename):
    return send_from_directory(EVIDENCE_DIR, filename)   # blocks paths outside evidence/


def csv_safe(value):
    """Stop spreadsheet apps from running text that starts with = + - @ as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@app.route("/admin/export.csv")
@admin_required
def admin_export():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Attempt", "Candidate", "Email", "Exam", "Marks", "Total marks", "Started",
                     "Minutes", "Violations", "Risk points", "Risk level", "Final score",
                     "Suspended", "Review status"])
    for r in build_attempt_rows():
        writer.writerow([
            r["id"], csv_safe(r["full_name"]), csv_safe(r["email"]), csv_safe(r["exam_title"]),
            r["score"] if r["score"] is not None else "",
            r["total_marks"] if r["total_marks"] is not None else "",
            r["started"], r["minutes"] if r["minutes"] is not None else "",
            r["violations"], r["risk"], r["level"],
            r["final"] if r["final"] is not None else "",
            "Yes" if r["suspended"] else "No",
            STATUS_LABELS.get(r["review_status"], r["review_status"]),
        ])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=secureexam_report.csv"})


# ---------------------------------------------------------------- admin: exam builder
def read_exam_form():
    title = request.form.get("title", "").strip()[:150]
    description = request.form.get("description", "").strip()[:500]
    try:
        duration = int(request.form.get("duration", ""))
        start = datetime.strptime(request.form.get("start", ""), DT_FORMAT)
        end = datetime.strptime(request.form.get("end", ""), DT_FORMAT)
    except ValueError:
        return None, "Please fill in the duration, opening time and closing time."
    if not title:
        return None, "Please enter an exam title."
    if not 1 <= duration <= 600:
        return None, "The duration must be between 1 and 600 minutes."
    if end <= start:
        return None, "The closing time must be after the opening time."
    return {"title": title, "description": description, "duration": duration,
            "start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
            "show_answers": 1 if request.form.get("show_answers") == "on" else 0}, None




@app.route("/admin/exams")
@admin_required
def admin_exams():
    conn = get_db()
    rows = conn.execute("""
        SELECT e.*,
               (SELECT COUNT(*) FROM questions q WHERE q.exam_id = e.id) AS qcount,
               (SELECT COALESCE(SUM(marks), 0) FROM questions q WHERE q.exam_id = e.id) AS total_marks,
               (SELECT COUNT(*) FROM exam_attempts a WHERE a.exam_id = e.id) AS attempts
        FROM exams e ORDER BY e.start_time DESC
    """).fetchall()
    conn.close()

    now = now_local()
    exams = []
    for r in rows:
        d = dict(r)
        if not r["published"]:
            d["label"], d["pill"] = "Draft", "wait"
        elif now < parse_dt(r["start_time"]):
            d["label"], d["pill"] = "Scheduled", "warn"
        elif now > parse_dt(r["end_time"]):
            d["label"], d["pill"] = "Closed", "wait"
        else:
            d["label"], d["pill"] = "Live", "ok"
        exams.append(d)
    return render_template("admin_exams.html", exams=exams)


@app.route("/admin/exams/new", methods=["GET", "POST"])
@app.route("/admin/exams/<int:exam_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_exam_form(exam_id=None):
    conn = get_db()
    exam_row = None
    if exam_id:
        exam_row = conn.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
        if exam_row is None:
            conn.close()
            abort(404)

    if exam_row:
        form = {"title": exam_row["title"], "description": exam_row["description"] or "",
                "duration": exam_row["duration_minutes"],
                "start": exam_row["start_time"][:16], "end": exam_row["end_time"][:16],
                "show_answers": exam_row["show_answers"]}
    else:
        form = {"title": "", "description": "", "duration": 180, "start": "", "end": "",
                "show_answers": 0}

    if request.method == "POST":
        values, error = read_exam_form()
        if error:
            flash(error, "error")
            form = request.form.to_dict()
        elif exam_row:
            conn.execute(
                "UPDATE exams SET title = ?, description = ?, duration_minutes = ?, start_time = ?, "
                "end_time = ?, show_answers = ? WHERE id = ?",
                (values["title"], values["description"], values["duration"], values["start"],
                 values["end"], values["show_answers"], exam_id))
            conn.commit()
            conn.close()
            flash("Exam updated.", "success")
            return redirect(url_for("admin_exams"))
        else:
            cur = conn.execute(
                "INSERT INTO exams (title, description, duration_minutes, start_time, end_time, "
                "show_answers, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (values["title"], values["description"], values["duration"], values["start"],
                 values["end"], values["show_answers"], session["user_id"]))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            flash("Exam created. Now add the questions.", "success")
            return redirect(url_for("admin_exam_questions", exam_id=new_id))

    conn.close()
    return render_template("admin_exam_form.html", exam=exam_row, form=form)


@app.route("/admin/exams/<int:exam_id>/publish", methods=["POST"])
@admin_required
def admin_exam_publish(exam_id):
    conn = get_db()
    exam_row = conn.execute("SELECT published FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if exam_row is None:
        conn.close()
        abort(404)
    qcount = conn.execute("SELECT COUNT(*) FROM questions WHERE exam_id = ?", (exam_id,)).fetchone()[0]
    if not exam_row["published"] and qcount == 0:
        flash("Add at least one question before publishing.", "error")
    else:
        conn.execute("UPDATE exams SET published = ? WHERE id = ?", (0 if exam_row["published"] else 1, exam_id))
        conn.commit()
        flash("Exam unpublished." if exam_row["published"] else "Exam published. Candidates can see it now.", "success")
    conn.close()
    return redirect(request.referrer or url_for("admin_exams"))


@app.route("/admin/exams/<int:exam_id>/delete", methods=["POST"])
@admin_required
def admin_exam_delete(exam_id):
    conn = get_db()
    attempts = conn.execute("SELECT COUNT(*) FROM exam_attempts WHERE exam_id = ?", (exam_id,)).fetchone()[0]
    if attempts:
        flash("This exam already has attempts, so it cannot be deleted. Unpublish it instead.", "error")
    else:
        conn.execute("DELETE FROM questions WHERE exam_id = ?", (exam_id,))
        conn.execute("DELETE FROM exams WHERE id = ?", (exam_id,))
        conn.commit()
        flash("Exam deleted.", "success")
    conn.close()
    return redirect(url_for("admin_exams"))


@app.route("/admin/exams/<int:exam_id>/questions", methods=["GET", "POST"])
@admin_required
def admin_exam_questions(exam_id):
    conn = get_db()
    exam_row = conn.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if exam_row is None:
        conn.close()
        abort(404)
    locked = conn.execute("SELECT COUNT(*) FROM exam_attempts WHERE exam_id = ?", (exam_id,)).fetchone()[0] > 0

    editing = {"id": None, "text": "", "option_a": "", "option_b": "", "option_c": "",
               "option_d": "", "correct": "a", "marks": 1, "negative": 0}

    if request.method == "POST":
        if locked:
            conn.close()
            flash("Candidates have already attempted this exam, so its questions can no longer be changed.", "error")
            return redirect(url_for("admin_exam_questions", exam_id=exam_id))

        f = request.form
        qid = f.get("qid", "")
        editing = {"id": int(qid) if qid.isdigit() else None,
                   "text": f.get("text", "").strip()[:2000],
                   "option_a": f.get("option_a", "").strip()[:300],
                   "option_b": f.get("option_b", "").strip()[:300],
                   "option_c": f.get("option_c", "").strip()[:300],
                   "option_d": f.get("option_d", "").strip()[:300],
                   "correct": f.get("correct", ""),
                   "marks": f.get("marks", "1"), "negative": f.get("negative", "0")}
        try:
            marks, negative = float(editing["marks"]), float(editing["negative"])
        except ValueError:
            marks = negative = -1
        options = [editing["option_" + k] for k in "abcd"]

        if (not editing["text"] or not all(options) or editing["correct"] not in list("abcd")
                or marks <= 0 or negative < 0):
            flash("Please enter the question, all four options, the correct answer and valid marks.", "error")
        else:
            values = (editing["text"], *options, editing["correct"], marks, negative)
            if editing["id"]:
                conn.execute(
                    "UPDATE questions SET text = ?, option_a = ?, option_b = ?, option_c = ?, option_d = ?, "
                    "correct = ?, marks = ?, negative = ? WHERE id = ? AND exam_id = ?",
                    (*values, editing["id"], exam_id))
            else:
                position = conn.execute(
                    "SELECT COALESCE(MAX(position), 0) + 1 FROM questions WHERE exam_id = ?", (exam_id,)).fetchone()[0]
                conn.execute(
                    "INSERT INTO questions (exam_id, position, text, option_a, option_b, option_c, option_d, "
                    "correct, marks, negative) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (exam_id, position, *values))
            conn.commit()
            conn.close()
            flash("Question saved.", "success")
            return redirect(url_for("admin_exam_questions", exam_id=exam_id))
    else:
        edit_id = request.args.get("edit", type=int)
        if edit_id:
            row = conn.execute("SELECT * FROM questions WHERE id = ? AND exam_id = ?", (edit_id, exam_id)).fetchone()
            if row:
                editing = dict(row)

    questions = conn.execute(
        "SELECT * FROM questions WHERE exam_id = ? ORDER BY position, id", (exam_id,)).fetchall()
    conn.close()
    total = sum(q["marks"] for q in questions)
    return render_template("admin_questions.html", exam=exam_row, questions=questions,
                           editing=editing, locked=locked, total=total)


@app.route("/admin/questions/<int:question_id>/delete", methods=["POST"])
@admin_required
def admin_question_delete(question_id):
    conn = get_db()
    q = conn.execute("SELECT exam_id FROM questions WHERE id = ?", (question_id,)).fetchone()
    if q is None:
        conn.close()
        abort(404)
    exam_id = q["exam_id"]
    locked = conn.execute("SELECT COUNT(*) FROM exam_attempts WHERE exam_id = ?", (exam_id,)).fetchone()[0] > 0
    if locked:
        flash("Candidates have already attempted this exam, so its questions can no longer be changed.", "error")
    else:
        conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        conn.commit()
        flash("Question deleted.", "success")
    conn.close()
    return redirect(url_for("admin_exam_questions", exam_id=exam_id))

CSV_LOOKUP = {
    "question": "text", "text": "text", "question_text": "text",
    "option_a": "option_a", "optiona": "option_a", "a": "option_a",
    "option_b": "option_b", "optionb": "option_b", "b": "option_b",
    "option_c": "option_c", "optionc": "option_c", "c": "option_c",
    "option_d": "option_d", "optiond": "option_d", "d": "option_d",
    "correct": "correct", "answer": "correct", "correct_answer": "correct", "correct_option": "correct",
    "marks": "marks", "mark": "marks",
    "negative": "negative", "negative_marks": "negative", "negative_marking": "negative",
}
MAX_IMPORT_ROWS = 500


def parse_question_csv(raw, default_marks, default_negative):
    """Return (questions, errors). Nothing is saved here."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")      # Excel's default "CSV" on Windows

    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return [], ["The file is empty."]
    delimiter = ";" if lines[0].count(";") > lines[0].count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(reader, [])

    columns = {}
    for index, name in enumerate(header):
        field = CSV_LOOKUP.get(re.sub(r"[\s\-]+", "_", name.strip().lower()))
        if field and field not in columns:
            columns[field] = index
    needed = ["text", "option_a", "option_b", "option_c", "option_d", "correct"]
    missing = [f for f in needed if f not in columns]
    if missing:
        return [], ["Missing column(s): " + ", ".join(missing) + ". Download the sample file to see the format."]

    def cell(row, field):
        i = columns.get(field)
        return row[i].strip() if i is not None and i < len(row) else ""

    questions, errors, seen = [], [], 0
    for number, row in enumerate(reader, start=2):
        if not any(c.strip() for c in row):
            continue
        seen += 1
        if seen > MAX_IMPORT_ROWS:
            errors.append(f"The file has more than {MAX_IMPORT_ROWS} questions. Please split it.")
            break

        problems = []
        qtext = cell(row, "text")
        options = [cell(row, "option_" + k) for k in "abcd"]
        correct = cell(row, "correct").lower()

        if not qtext:
            problems.append("the question is empty")
        elif len(qtext) > 2000:
            problems.append("the question is longer than 2000 characters")
        if not all(options):
            problems.append("all four options are required")
        elif any(len(o) > 300 for o in options):
            problems.append("an option is longer than 300 characters")
        if correct not in list("abcd"):
            problems.append("the correct answer must be a, b, c or d")
        try:
            marks = float(cell(row, "marks") or default_marks)
            negative = float(cell(row, "negative") or default_negative)
            if marks <= 0 or negative < 0:
                problems.append("marks must be above 0 and negative marks cannot be below 0")
        except ValueError:
            problems.append("marks and negative marks must be numbers")

        if problems:
            errors.append(f"Row {number}: " + "; ".join(problems) + ".")
        else:
            questions.append((qtext, *options, correct, marks, negative))
    return questions, errors


@app.route("/admin/questions/sample.csv")
@admin_required
def admin_questions_sample():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["question", "option_a", "option_b", "option_c", "option_d", "correct", "marks", "negative"])
    writer.writerow(["Which protocol is used to load secure web pages?", "HTTP", "HTTPS", "FTP", "SMTP", "b", 1, 0.33])
    writer.writerow(["What does CPU stand for?", "Central Processing Unit", "Computer Personal Unit",
                     "Central Program Utility", "Control Processing Unit", "a", 1, 0.33])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=questions_sample.csv"})


@app.route("/admin/exams/<int:exam_id>/questions/import", methods=["POST"])
@admin_required
def admin_questions_import(exam_id):
    conn = get_db()
    exam_row = conn.execute("SELECT id FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if exam_row is None:
        conn.close()
        abort(404)
    locked = conn.execute("SELECT COUNT(*) FROM exam_attempts WHERE exam_id = ?", (exam_id,)).fetchone()[0] > 0
    back = redirect(url_for("admin_exam_questions", exam_id=exam_id))
    if locked:
        conn.close()
        flash("Candidates have already attempted this exam, so its questions can no longer be changed.", "error")
        return back

    upload = request.files.get("file")
    if not upload or not upload.filename:
        conn.close()
        flash("Please choose a CSV file.", "error")
        return back
    if not upload.filename.lower().endswith(".csv"):
        conn.close()
        flash("The file must be a .csv file. In Excel use Save As > CSV.", "error")
        return back
    try:
        default_marks = float(request.form.get("default_marks", "1"))
        default_negative = float(request.form.get("default_negative", "0"))
    except ValueError:
        conn.close()
        flash("Default marks must be numbers.", "error")
        return back

    parsed, errors = parse_question_csv(upload.read(), default_marks, default_negative)
    if errors:
        conn.close()
        flash("Nothing was imported. Please fix these problems and upload the file again:", "error")
        for message in errors[:8]:
            flash(message, "error")
        if len(errors) > 8:
            flash(f"...and {len(errors) - 8} more problem(s).", "error")
        return back
    if not parsed:
        conn.close()
        flash("The file contains no questions.", "error")
        return back

    if request.form.get("replace") == "on":
        conn.execute("DELETE FROM questions WHERE exam_id = ?", (exam_id,))
    position = conn.execute(
        "SELECT COALESCE(MAX(position), 0) FROM questions WHERE exam_id = ?", (exam_id,)).fetchone()[0]
    conn.executemany(
        "INSERT INTO questions (exam_id, position, text, option_a, option_b, option_c, option_d, "
        "correct, marks, negative) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(exam_id, position + i, *q) for i, q in enumerate(parsed, start=1)])
    conn.commit()
    conn.close()
    flash(f"{len(parsed)} question(s) imported.", "success")
    return back

@app.route("/admin/api/alerts")
@admin_required
def admin_alerts():
    conn = get_db()
    finalize_overdue(conn)
    live = conn.execute("""
        SELECT a.id, u.full_name, e.title
        FROM exam_attempts a
        JOIN users u ON u.id = a.user_id
        LEFT JOIN exams e ON e.id = a.exam_id
        WHERE a.exam_id IS NOT NULL AND a.submitted = 0
    """).fetchall()
    violations = conn.execute("""
        SELECT v.attempt_id, v.type, v.severity
        FROM violations v JOIN exam_attempts a ON a.id = v.attempt_id
        WHERE a.exam_id IS NOT NULL AND a.submitted = 0
    """).fetchall()
    pending = conn.execute(
        "SELECT COUNT(*) FROM exam_attempts WHERE suspended = 1 AND review_status = 'pending'"
    ).fetchone()[0]
    conn.close()

    grouped = {}
    for v in violations:
        grouped.setdefault(v["attempt_id"], []).append((v["type"], v["severity"]))

    attempts = []
    for a in live:
        summary = risk.calculate(grouped.get(a["id"], []))
        attempts.append({"id": a["id"], "name": a["full_name"], "exam": a["title"] or "",
                         "risk": summary["score"], "level": summary["level"],
                         "stage": risk.stage(summary["score"]), "count": len(grouped.get(a["id"], []))})
    attempts.sort(key=lambda x: -x["risk"])
    return jsonify(live=attempts, pending_suspended=pending)

if __name__ == "__main__":
    app.run(debug=True)