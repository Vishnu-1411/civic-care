import os
import math
import shutil
import sqlite3
import tempfile
import uuid
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, abort, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from ai_engine import analyze_complaint, text_similarity

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
IS_VERCEL = os.environ.get("VERCEL") == "1"
if IS_VERCEL:
    # Vercel functions are read-only; /tmp storage is temporary across cold starts.
    RUNTIME_DIR = os.environ.get("CIVICCARE_RUNTIME_DIR", os.path.join(tempfile.gettempdir(), "civiccare"))
    DB_PATH = os.path.join(RUNTIME_DIR, "civiccare.db")
    UPLOAD_DIR = os.path.join(RUNTIME_DIR, "uploads")
else:
    RUNTIME_DIR = os.path.join(BASE_DIR, "instance")
    DB_PATH = os.path.join(RUNTIME_DIR, "civiccare.db")
    UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
os.makedirs(RUNTIME_DIR, exist_ok=True)
if IS_VERCEL:
    packaged_db = os.path.join(BASE_DIR, "instance", "civiccare.db")
    if os.path.isfile(packaged_db) and not os.path.exists(DB_PATH):
        shutil.copy2(packaged_db, DB_PATH)
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
secret_key = os.environ.get("SECRET_KEY")
if IS_VERCEL and not secret_key:
    raise RuntimeError("Set SECRET_KEY in the Vercel project environment before deployment.")
app.secret_key = secret_key or "change-this-demo-secret-before-deployment"
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["GOOGLE_MAPS_API_KEY"] = os.environ.get("GOOGLE_MAPS_API_KEY", "")


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def add_column_if_missing(con, table, column, definition):
    existing = {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
      password TEXT NOT NULL, role TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS complaints (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id INTEGER NOT NULL, title TEXT NOT NULL,
      description TEXT NOT NULL, category TEXT NOT NULL,
      location TEXT NOT NULL, priority TEXT NOT NULL,
      ai_reason TEXT, photo TEXT, status TEXT DEFAULT 'Pending',
      assigned_to INTEGER, duplicate_of INTEGER,
      created_at TEXT NOT NULL, resolution_note TEXT,
      after_photo TEXT,
      FOREIGN KEY(user_id) REFERENCES users(id),
      FOREIGN KEY(assigned_to) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS complaint_updates (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      complaint_id INTEGER NOT NULL,
      status TEXT NOT NULL,
      note TEXT NOT NULL,
      updated_by TEXT NOT NULL,
      created_at TEXT NOT NULL,
      FOREIGN KEY(complaint_id) REFERENCES complaints(id) ON DELETE CASCADE
    );
    """)
    # Safe schema migration for people upgrading an existing CivicCare database.
    add_column_if_missing(con, "complaints", "complaint_code", "TEXT")
    add_column_if_missing(con, "complaints", "latitude", "REAL")
    add_column_if_missing(con, "complaints", "longitude", "REAL")
    add_column_if_missing(con, "complaints", "duplicate_score", "REAL")
    add_column_if_missing(con, "complaints", "duplicate_reason", "TEXT")

    seeds = [
      ("Demo Citizen", "citizen@demo.com", "citizen123", "citizen"),
      ("Demo Admin", "admin@demo.com", "admin123", "admin"),
      ("Demo Worker", "worker@demo.com", "worker123", "worker"),
      ("Field Worker 2", "worker2@demo.com", "worker123", "worker"),
    ]
    for name, email, password, role in seeds:
        if not con.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
            con.execute("INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
                        (name, email, generate_password_hash(password), role))

    # Backfill stable public IDs and initial history for older demo complaints.
    old_rows = con.execute("SELECT id, created_at, status, complaint_code FROM complaints").fetchall()
    for row in old_rows:
        year = (row["created_at"] or datetime.now().strftime("%Y"))[:4]
        code = row["complaint_code"] or f"CIV-{year}-{row['id']:06d}"
        con.execute("UPDATE complaints SET complaint_code=? WHERE id=?", (code, row["id"]))
        if not con.execute("SELECT id FROM complaint_updates WHERE complaint_id=?", (row["id"],)).fetchone():
            con.execute("INSERT INTO complaint_updates(complaint_id,status,note,updated_by,created_at) VALUES(?,?,?,?,?)",
                        (row["id"], row["status"] or "Pending", "Complaint imported into CivicCare tracking.", "System", row["created_at"] or datetime.now().strftime("%Y-%m-%d %H:%M")))
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_complaint_code ON complaints(complaint_code)")
    con.commit()
    con.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def role_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if session.get("role") not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


def current_user():
    if not session.get("user_id"):
        return None
    con = db()
    user = con.execute("SELECT id,name,email,role FROM users WHERE id=?", (session["user_id"],)).fetchone()
    con.close()
    return user


def haversine_m(lat1, lon1, lat2, lon2):
    radius = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def find_possible_duplicate(con, title, description, category, latitude, longitude):
    """Compare the new report against all stored reports; flag, never auto-merge."""
    rows = con.execute("""SELECT id, title, description, category, latitude, longitude,
                         complaint_code, status FROM complaints ORDER BY id DESC""").fetchall()
    best = None
    new_text = f"{title} {description}"
    for old in rows:
        if old["latitude"] is None or old["longitude"] is None:
            continue
        distance = haversine_m(latitude, longitude, old["latitude"], old["longitude"])
        similarity = text_similarity(new_text, f"{old['title']} {old['description']}")
        same_category = category == old["category"]
        # Candidate when close and semantically similar, or very similar nearby text.
        likely = (same_category and distance <= 200 and similarity >= 0.18) or (distance <= 1000 and similarity >= 0.62)
        if likely:
            distance_score = max(0.0, 1.0 - distance / 1000.0)
            score = round(0.65 * similarity + 0.35 * distance_score, 3)
            if best is None or score > best["score"]:
                best = {"id": old["id"], "code": old["complaint_code"], "distance": round(distance),
                        "similarity": similarity, "score": score, "status": old["status"]}
    if not best:
        return None
    best["reason"] = (f"AI found a similar {category} report about {best['distance']} m away "
                      f"(text similarity {int(best['similarity'] * 100)}%). Admin review required.")
    return best


@app.context_processor
def inject_globals():
    return {"current_user": current_user(), "google_maps_api_key": app.config["GOOGLE_MAPS_API_KEY"]}


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        con = db()
        user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        con.close()
        if user and check_password_hash(user["password"], password):
            session.clear()
            session.update(user_id=user["id"], name=user["name"], role=user["role"])
            flash("Welcome back, " + user["name"] + "!", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 6:
            flash("Enter your name, a valid email and a password of at least 6 characters.", "error")
            return render_template("register.html")
        con = db()
        try:
            con.execute("INSERT INTO users(name,email,password,role) VALUES(?,?,?,'citizen')",
                        (name, email, generate_password_hash(password)))
            con.commit()
            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("That email is already registered.", "error")
        finally:
            con.close()
    return render_template("register.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("home"))


@app.route("/track", methods=["GET", "POST"])
def track_form():
    if request.method == "POST":
        code = request.form.get("complaint_code", "").strip().upper()
        return redirect(url_for("track_complaint", complaint_code=code))
    return render_template("track_form.html")


@app.route("/track/<complaint_code>")
def track_complaint(complaint_code):
    con = db()
    complaint = con.execute("""SELECT c.*, w.name AS worker_name FROM complaints c
        LEFT JOIN users w ON c.assigned_to=w.id WHERE upper(c.complaint_code)=?""",
        (complaint_code.upper(),)).fetchone()
    updates = []
    if complaint:
        updates = con.execute("SELECT * FROM complaint_updates WHERE complaint_id=? ORDER BY id ASC",
                              (complaint["id"],)).fetchall()
    con.close()
    if not complaint:
        flash("No complaint was found with that ID. Check the ID and try again.", "error")
        return redirect(url_for("track_form"))
    return render_template("track_complaint.html", complaint=complaint, updates=updates)


@app.route("/dashboard")
@login_required
def dashboard():
    role = session["role"]
    con = db()
    if role == "citizen":
        rows = con.execute("""SELECT c.*, u.name AS worker_name FROM complaints c
          LEFT JOIN users u ON c.assigned_to=u.id WHERE c.user_id=? ORDER BY c.id DESC""",
          (session["user_id"],)).fetchall()
        stats = {"total": len(rows), "pending": sum(r["status"] == "Pending" for r in rows),
                 "progress": sum(r["status"] == "In Progress" for r in rows),
                 "resolved": sum(r["status"] == "Resolved" for r in rows)}
        con.close()
        return render_template("citizen_dashboard.html", complaints=rows, stats=stats)
    if role == "admin":
        rows = con.execute("""SELECT c.*, u.name AS citizen_name, w.name AS worker_name
          FROM complaints c JOIN users u ON c.user_id=u.id
          LEFT JOIN users w ON c.assigned_to=w.id ORDER BY
          CASE c.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END, c.id DESC""").fetchall()
        workers = con.execute("SELECT id,name FROM users WHERE role='worker'").fetchall()
        counts = con.execute("""SELECT COUNT(*) total, SUM(status='Pending') pending,
          SUM(status='In Progress') progress, SUM(status='Resolved') resolved FROM complaints""").fetchone()
        map_complaints = [dict(id=r["id"], code=r["complaint_code"], title=r["title"],
                               category=r["category"], status=r["status"], priority=r["priority"],
                               lat=r["latitude"], lng=r["longitude"], duplicate_of=r["duplicate_of"])
                          for r in rows if r["latitude"] is not None and r["longitude"] is not None]
        con.close()
        return render_template("admin_dashboard.html", complaints=rows, workers=workers,
                               counts=counts, map_complaints=map_complaints)
    rows = con.execute("""SELECT c.*, u.name AS citizen_name FROM complaints c
      JOIN users u ON c.user_id=u.id WHERE c.assigned_to=? ORDER BY c.id DESC""",
      (session["user_id"],)).fetchall()
    con.close()
    return render_template("worker_dashboard.html", complaints=rows)


@app.route("/complaint/new", methods=["GET", "POST"])
@login_required
@role_required("citizen")
def new_complaint():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        location = request.form.get("location", "").strip()
        try:
            latitude = float(request.form.get("latitude", ""))
            longitude = float(request.form.get("longitude", ""))
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError
        except (TypeError, ValueError):
            flash("Please select the exact issue location by placing a pin on the map.", "error")
            return render_template("new_complaint.html")
        if not title or not description or not location:
            flash("Please complete the title, description and location.", "error")
            return render_template("new_complaint.html")
        photo_name = None
        upload = request.files.get("photo")
        if upload and upload.filename:
            if not allowed_file(upload.filename):
                flash("Photo must be PNG, JPG, JPEG or WEBP.", "error")
                return render_template("new_complaint.html")
            photo_name = secure_filename(uuid.uuid4().hex + "_" + upload.filename)
            upload.save(os.path.join(UPLOAD_DIR, photo_name))

        ai = analyze_complaint(title + " " + description)
        con = db()
        duplicate = find_possible_duplicate(con, title, description, ai["category"], latitude, longitude)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        cur = con.execute("""INSERT INTO complaints
          (user_id,title,description,category,location,priority,ai_reason,photo,duplicate_of,
           created_at,latitude,longitude,duplicate_score,duplicate_reason)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (session["user_id"], title, description, ai["category"], location, ai["priority"],
           ai["reason"], photo_name, duplicate["id"] if duplicate else None, created_at,
           latitude, longitude, duplicate["score"] if duplicate else None,
           duplicate["reason"] if duplicate else None))
        complaint_pk = cur.lastrowid
        complaint_code = f"CIV-{datetime.now().year}-{complaint_pk:06d}"
        con.execute("UPDATE complaints SET complaint_code=? WHERE id=?", (complaint_code, complaint_pk))
        initial_note = "Complaint submitted. AI category and priority suggestions generated."
        if duplicate:
            initial_note += f" Possible duplicate of {duplicate['code']}; administrator review requested."
        con.execute("INSERT INTO complaint_updates(complaint_id,status,note,updated_by,created_at) VALUES(?,?,?,?,?)",
                    (complaint_pk, "Pending", initial_note, session.get("name", "Citizen"), created_at))
        con.commit()
        con.close()
        if duplicate:
            flash(f"Submitted as {complaint_code}. AI flagged a possible duplicate of {duplicate['code']} for admin review.", "success")
        else:
            flash(f"Complaint submitted successfully. Your tracking ID is {complaint_code}.", "success")
        return redirect(url_for("track_complaint", complaint_code=complaint_code))
    return render_template("new_complaint.html")


@app.route("/admin/complaint/<int:cid>", methods=["POST"])
@login_required
@role_required("admin")
def admin_update(cid):
    worker = request.form.get("worker") or None
    status = request.form.get("status", "Pending")
    if status not in ["Pending", "In Progress", "Resolved"]:
        abort(400)
    con = db()
    complaint = con.execute("SELECT complaint_code,status,assigned_to FROM complaints WHERE id=?", (cid,)).fetchone()
    if not complaint:
        con.close()
        abort(404)
    if worker:
        valid = con.execute("SELECT id FROM users WHERE id=? AND role='worker'", (worker,)).fetchone()
        if not valid:
            worker = None
    con.execute("UPDATE complaints SET assigned_to=?, status=? WHERE id=?", (worker, status, cid))
    worker_name = con.execute("SELECT name FROM users WHERE id=?", (worker,)).fetchone() if worker else None
    note = f"Admin updated status to {status}."
    if worker_name:
        note += f" Assigned to {worker_name['name']}."
    if status != complaint["status"] or worker != complaint["assigned_to"]:
        con.execute("INSERT INTO complaint_updates(complaint_id,status,note,updated_by,created_at) VALUES(?,?,?,?,?)",
                    (cid, status, note, session.get("name", "Admin"), datetime.now().strftime("%Y-%m-%d %H:%M")))
    con.commit()
    code = complaint["complaint_code"]
    con.close()
    flash(f"{code} updated.", "success")
    return redirect(url_for("dashboard"))


@app.route("/worker/complaint/<int:cid>", methods=["POST"])
@login_required
@role_required("worker")
def worker_update(cid):
    status = request.form.get("status", "In Progress")
    note = request.form.get("note", "").strip()
    if status not in ["In Progress", "Resolved"]:
        abort(400)
    con = db()
    row = con.execute("SELECT id,complaint_code,status FROM complaints WHERE id=? AND assigned_to=?",
                      (cid, session["user_id"])).fetchone()
    if not row:
        con.close()
        abort(403)
    after_name = None
    upload = request.files.get("after_photo")
    if upload and upload.filename:
        if not allowed_file(upload.filename):
            con.close()
            flash("After-work photo must be PNG, JPG, JPEG or WEBP.", "error")
            return redirect(url_for("dashboard"))
        after_name = secure_filename(uuid.uuid4().hex + "_after_" + upload.filename)
        upload.save(os.path.join(UPLOAD_DIR, after_name))
    con.execute("""UPDATE complaints SET status=?, resolution_note=COALESCE(?,resolution_note),
      after_photo=COALESCE(?,after_photo) WHERE id=?""", (status, note or None, after_name, cid))
    update_note = note or f"Field worker updated status to {status}."
    con.execute("INSERT INTO complaint_updates(complaint_id,status,note,updated_by,created_at) VALUES(?,?,?,?,?)",
                (cid, status, update_note, session.get("name", "Field Worker"), datetime.now().strftime("%Y-%m-%d %H:%M")))
    con.commit()
    code = row["complaint_code"]
    con.close()
    flash(f"{code} progress updated.", "success")
    return redirect(url_for("dashboard"))


@app.errorhandler(403)
def forbidden(e):
    return render_template("message.html", title="Access restricted", message="This page is not available for your account role."), 403


@app.errorhandler(404)
def not_found(e):
    return render_template("message.html", title="Not found", message="The page or complaint could not be found."), 404


init_db()

if __name__ == "__main__":
    app.run(debug=True)
