import sqlite3
from functools import wraps
import re
import csv
import io

from flask import abort, Response, send_from_directory
from modules import risk
import time
from pathlib import Path
import random
import secrets
from modules import face_auth, objects, audio, deepfake
import cv2
import numpy as np
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify


from werkzeug.security import generate_password_hash, check_password_hash

from modules.db import get_db, init_db

app = Flask(__name__)
app.secret_key = "change-this-later"
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # reject uploads over 3 MB
BASE_DIR = Path(__file__).resolve().parent
EVIDENCE_DIR = BASE_DIR / "evidence"

# violation type -> severity points (used later for risk scoring)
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

init_db()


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
            session["role"] = user["role"]
            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            return redirect(url_for("exam"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/exam")
@login_required
def exam():
    """Step 1: face verification, consent and system check."""
    conn = get_db()
    row = conn.execute("SELECT face_embedding FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()

    if row is None:
        session.clear()
        return redirect(url_for("login"))
    if row["face_embedding"] is None:
        return redirect(url_for("face_enroll_page"))

    session.pop("consented", None)
    session.pop("face_verified", None)
    session.pop("attempt_id", None)
    session.pop("liveness", None)
    return render_template("exam_check.html", name=session["name"])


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

    if "attempt_id" not in session:
        conn = get_db()
        cur = conn.execute("INSERT INTO exam_attempts (user_id) VALUES (?)", (session["user_id"],))
        conn.commit()
        session["attempt_id"] = cur.lastrowid
        conn.close()

    return render_template("exam_session.html", name=session["name"])


@app.route("/exam/finish", methods=["POST"])
@login_required
def exam_finish():
    attempt_id = session.pop("attempt_id", None)
    suspended = False
    if attempt_id:
        conn = get_db()
        row = conn.execute(
            "SELECT suspended FROM exam_attempts WHERE id = ? AND user_id = ?",
            (attempt_id, session["user_id"]),
        ).fetchone()
        suspended = bool(row and row["suspended"])
        conn.execute(
            "UPDATE exam_attempts SET ended_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (attempt_id, session["user_id"]),
        )
        conn.commit()
        conn.close()
    session.pop("consented", None)
    return render_template("exam_done.html", name=session["name"], suspended=suspended)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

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

    evidence_path = None
    image = face_auth.decode_image(data.get("image", ""))
    if image is not None:
        folder = EVIDENCE_DIR / f"attempt_{attempt_id}"
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{int(time.time() * 1000)}_{vtype}.jpg"
        cv2.imwrite(str(folder / filename), image)
        evidence_path = f"attempt_{attempt_id}/{filename}"

    conn = get_db()
    conn.execute(
        "INSERT INTO violations (attempt_id, user_id, type, severity, evidence_path) VALUES (?, ?, ?, ?, ?)",
        (attempt_id, session["user_id"], vtype, VIOLATIONS[vtype], evidence_path),
    )
    rows = conn.execute(
        "SELECT type, severity FROM violations WHERE attempt_id = ?", (attempt_id,)
    ).fetchall()
    summary = risk.calculate([(r["type"], r["severity"]) for r in rows])
    suspend = risk.SUSPEND_AT is not None and summary["score"] >= risk.SUSPEND_AT
    if suspend:
        conn.execute("UPDATE exam_attempts SET suspended = 1 WHERE id = ?", (attempt_id,))
    conn.commit()
    conn.close()

    # The candidate is not told the score, only the count and whether the exam is suspended.
    return jsonify(ok=True, total=len(rows), suspend=suspend)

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

STATUS_LABELS = {
    "pending": "Pending review",
    "cleared": "Cleared",
    "confirmed": "Misconduct confirmed",
    "followup": "Needs follow-up",
}


@app.template_filter("status_label")
def status_label(value):
    return STATUS_LABELS.get(value, value)


@app.template_filter("type_label")
def type_label(value):
    return value.replace("_", " ").title()


def build_attempt_rows():
    conn = get_db()
    attempts = conn.execute("""
        SELECT a.id, a.suspended, a.review_status,
               datetime(a.started_at, 'localtime') AS started,
               CAST((julianday(a.ended_at) - julianday(a.started_at)) * 1440 AS INTEGER) AS minutes,
               u.full_name, u.email
        FROM exam_attempts a JOIN users u ON u.id = a.user_id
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
        rows.append({**dict(a), "violations": len(items), "score": summary["score"], "level": summary["level"]})
    return rows


def load_attempt(attempt_id):
    conn = get_db()
    attempt = conn.execute("""
        SELECT a.*, datetime(a.started_at, 'localtime') AS started,
               datetime(a.ended_at, 'localtime') AS ended, u.full_name, u.email
        FROM exam_attempts a JOIN users u ON u.id = a.user_id WHERE a.id = ?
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
    if request.args.get("sort") == "risk":
        rows.sort(key=lambda r: -r["score"])
    return render_template("admin_dashboard.html", rows=rows, stats=stats, level=level)


@app.route("/admin/attempt/<int:attempt_id>")
@admin_required
def admin_attempt(attempt_id):
    attempt, violations, summary = load_attempt(attempt_id)
    return render_template("admin_attempt.html", attempt=attempt, violations=violations,
                           summary=summary, statuses=STATUS_LABELS, cap=risk.CAP_PER_TYPE)


@app.route("/admin/attempt/<int:attempt_id>/report")
@admin_required
def admin_report(attempt_id):
    attempt, violations, summary = load_attempt(attempt_id)
    return render_template("admin_report.html", attempt=attempt, violations=violations,
                           summary=summary, cap=risk.CAP_PER_TYPE)


@app.route("/admin/attempt/<int:attempt_id>/review", methods=["POST"])
@admin_required
def admin_review(attempt_id):
    decision = request.form.get("decision", "")
    if decision not in STATUS_LABELS:
        abort(400)
    note = request.form.get("note", "").strip()[:1000]
    conn = get_db()
    conn.execute(
        "UPDATE exam_attempts SET review_status = ?, review_note = ?, reviewed_by = ?, "
        "reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
        (decision, note, session["user_id"], attempt_id),
    )
    conn.commit()
    conn.close()
    flash("Review saved.", "success")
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
    writer.writerow(["Attempt", "Candidate", "Email", "Started", "Minutes", "Violations",
                     "Risk score", "Risk level", "Suspended", "Review status"])
    for r in build_attempt_rows():
        writer.writerow([r["id"], csv_safe(r["full_name"]), csv_safe(r["email"]), r["started"],
                         r["minutes"] if r["minutes"] is not None else "", r["violations"],
                         r["score"], r["level"], "Yes" if r["suspended"] else "No",
                         STATUS_LABELS.get(r["review_status"], r["review_status"])])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=secureexam_report.csv"})

if __name__ == "__main__":
    app.run(debug=True)