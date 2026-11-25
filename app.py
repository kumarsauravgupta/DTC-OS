"""DELHI TECHNICAL CAMPUS portal: Flask + MongoDB."""
import os
import time
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, request, send_from_directory, session
from pymongo import MongoClient
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

load_dotenv()
HERE = os.path.dirname(os.path.abspath(__file__))
UPLOADS = os.path.join(HERE, "uploads")
os.makedirs(UPLOADS, exist_ok=True)

app = Flask(__name__, static_folder="static")
app.secret_key = os.getenv("SECRET_KEY", "dev-only-change-me")
app.config.update(MAX_CONTENT_LENGTH=15 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

if os.getenv("USE_MOCK") == "1":
    import mongomock
    client = mongomock.MongoClient()
    print("WARNING: USE_MOCK=1, data lives in memory and is lost on restart.")
else:
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=6000)
    try:
        client.admin.command("ping")
    except Exception as e:
        raise SystemExit("Cannot reach MongoDB. Check MONGO_URI in .env (and Atlas Network Access).\n" + str(e)[:300])
db = client[os.getenv("DB_NAME", "dtc_portal")]

DEFAULT_HASH = generate_password_hash(os.getenv("DEFAULT_PASSWORD", "dtc@campus"))
ALLOW = {  # which collections each role may write through /api/sync
    "faculty": {"students", "assigns", "exams", "complaints", "subjects", "log", "announcements"},
    "librarian": {"books", "issues"},
}


def need_login(f):
    @wraps(f)
    def wrapper(*a, **k):
        if "uid" not in session:
            return jsonify(error="Please log in."), 401
        return f(*a, **k)
    return wrapper


def rows(coll, q=None):
    return [{k: v for k, v in d.items() if k not in ("_id", "pw")} for d in db[coll].find(q or {})]


def msgs():
    docs = db.messages.find().sort("_id", -1).limit(100)
    return [{k: v for k, v in d.items() if k != "_id"} for d in docs][::-1]


def only(d, key):
    return {key: d[key]} if key in d else {}


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.post("/api/login")
def login():
    d = request.get_json(force=True, silent=True) or {}
    uid, pw = (d.get("uid") or "").strip(), d.get("pw") or ""
    if "@" in uid:
        u, role = db.students.find_one({"email": uid.lower()}), "student"
    else:
        digits = "".join(c for c in uid if c.isdigit())[-10:]
        u = db.staff.find_one({"phone": digits}) if len(digits) == 10 else None
        role = u["role"] if u else None
    if not u or not check_password_hash(u["pw"], pw):
        return jsonify(error="Incorrect login ID or password."), 401
    session.clear()
    session.update(role=role, uid=u["id"])
    return jsonify(role=role, id=u["id"], name=u["name"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/bootstrap")
@need_login
def bootstrap():
    role, uid = session["role"], session["uid"]
    k = str(uid)
    out = {"subjects": [s["id"] for s in db.subjects.find()], "books": rows("books"), "announcements": rows("announcements")}
    if role == "student":  # a student only receives their own records
        out["students"] = rows("students", {"_id": uid})
        out["assigns"] = [{**a, "subs": only(a.get("subs", {}), k)} for a in rows("assigns")]
        out["exams"] = [{**e, "marks": only(e.get("marks", {}), k), "hall": only(e.get("hall", {}), k)} for e in rows("exams")]
        out["issues"] = rows("issues", {"sid": uid})
        out["complaints"] = rows("complaints", {"sid": uid})
        out["log"] = [{**l, "p": only(l.get("p", {}), k)} for l in rows("log")]
    elif role == "faculty":
        for c in ("students", "assigns", "exams", "issues", "complaints", "log"):
            out[c] = rows(c)
    else:  # librarian
        out["students"] = [{x: s[x] for x in ("id", "name", "roll")} for s in rows("students")]
        out["issues"] = rows("issues")
    if role != "librarian":
        out["messages"] = msgs()
    return jsonify(out)


@app.post("/api/sync")
@need_login
def sync():
    changes = request.get_json(force=True, silent=True) or {}
    allowed = ALLOW.get(session["role"], set())
    for coll, v in changes.items():
        if coll not in allowed:
            return jsonify(error="Not allowed."), 403
        for doc in v.get("up", []):
            _id = doc.get("id")
            if _id is None:
                continue
            doc = {k: x for k, x in doc.items() if k not in ("_id", "pw")}
            on_insert = {}
            if coll == "students":
                on_insert["pw"] = DEFAULT_HASH
            if coll == "assigns":  # submissions are written only by students
                doc.pop("subs", None)
                on_insert["subs"] = {}
            op = {"$set": doc}
            if on_insert:
                op["$setOnInsert"] = on_insert
            db[coll].update_one({"_id": _id}, op, upsert=True)
    return jsonify(ok=True)


@app.post("/api/assigns/<int:aid>/submit")
@need_login
def submit(aid):
    if session["role"] != "student":
        abort(403)
    a, f = db.assigns.find_one({"_id": aid}), request.files.get("file")
    if not a or not f or not f.filename:
        return jsonify(error="Choose a file."), 400
    if a.get("due") and date.today().isoformat() > a["due"]:
        return jsonify(error="Closed. The due date has passed."), 403
    stored = f"{aid}_{session['uid']}_{secure_filename(f.filename) or 'upload'}"
    f.save(os.path.join(UPLOADS, stored))
    db.assigns.update_one({"_id": aid}, {"$set": {f"subs.{session['uid']}": {"file": f.filename, "stored": stored, "on": date.today().isoformat()}}})
    return jsonify(ok=True)


@app.get("/api/files/<int:aid>/<int:sid>")
@need_login
def download(aid, sid):
    if session["role"] != "faculty":
        abort(403)
    a = db.assigns.find_one({"_id": aid}) or abort(404)
    s = a.get("subs", {}).get(str(sid)) or abort(404)
    return send_from_directory(UPLOADS, s["stored"], as_attachment=True, download_name=s["file"])


@app.post("/api/complaints")
@need_login
def complain():
    if session["role"] != "student":
        abort(403)
    d = request.get_json(force=True, silent=True) or {}
    text = (d.get("text") or "").strip()
    if not text:
        return jsonify(error="Write something first."), 400
    cid = int(d.get("id") or time.time() * 1000)
    db.complaints.insert_one({"_id": cid, "id": cid, "sid": session["uid"], "text": text, "status": "Open", "date": date.today().isoformat()})
    return jsonify(id=cid)


@app.get("/api/messages")
@need_login
def get_messages():
    if session["role"] == "librarian":
        abort(403)
    return jsonify(msgs())


@app.post("/api/messages")
@need_login
def post_message():
    role, uid = session["role"], session["uid"]
    if role not in ("student", "faculty"):
        abort(403)
    text = ((request.get_json(force=True, silent=True) or {}).get("text") or "").strip()[:500]
    if not text:
        return jsonify(error="Write a message first."), 400
    me = (db.students if role == "student" else db.staff).find_one({"_id": uid})
    mid = int(time.time() * 1_000_000)
    doc = {"_id": mid, "id": mid, "role": role, "uid": uid, "name": me["name"], "text": text, "ts": datetime.now(timezone.utc).isoformat()}
    db.messages.insert_one(doc)
    doc.pop("_id")
    return jsonify(doc)


@app.delete("/api/<any(announcements,messages):coll>/<int:mid>")
@need_login
def remove(coll, mid):
    role, uid = session["role"], session["uid"]
    if coll == "announcements" and role == "faculty":
        db.announcements.delete_one({"_id": mid})
    elif coll == "messages":
        m = db.messages.find_one({"_id": mid})
        if not m or not (role == "faculty" or (m["role"] == role and m["uid"] == uid)):
            abort(403)
        db.messages.delete_one({"_id": mid})
    else:
        abort(403)
    return jsonify(ok=True)


@app.post("/api/reset")
@need_login
def reset():
    if session["role"] != "faculty":
        abort(403)
    for c in ("students", "staff", "subjects", "books", "issues", "assigns", "exams", "complaints", "log", "announcements", "messages"):
        db[c].delete_many({})
    seed()
    return jsonify(ok=True)


def seed():
    if db.staff.count_documents({}):
        return
    t = date.today()
    d = lambda n: (t + timedelta(days=n)).isoformat()
    X = ["DSA", "DBMS", "OS", "Maths", "Networks"]
    people = [
        (1, "Aarav Sharma", "01114802701", [18, 16, 14, 17, 12], ["Google Cloud Digital Leader", "NPTEL: Programming in C", "Cisco Networking Essentials"]),
        (2, "Diya Verma", "01114802702", [19, 18, 17, 20, 16], ["AWS Cloud Practitioner"]),
        (3, "Kabir Singh", "01114802703", [15, 13, 16, 14, 15], []),
        (4, "Meera Nair", "01114802704", [20, 19, 18, 19, 17], ["Meta Front-End Developer", "NPTEL: Data Structures"]),
    ]
    db.students.insert_many([{"_id": i, "id": i, "name": n, "roll": r, "email": n.lower().replace(" ", ".") + "@dtc.edu.in", "branch": "CSE", "sem": 3,
                              "att": {x: [a[j], 20] for j, x in enumerate(X)}, "certs": c, "pw": DEFAULT_HASH} for i, n, r, a, c in people])
    db.staff.insert_many([{"_id": 1, "id": 1, "role": "faculty", "name": "Prof. Rao", "phone": "9000000001", "pw": DEFAULT_HASH},
                          {"_id": 2, "id": 2, "role": "librarian", "name": "Mrs. Sharma", "phone": "9000000002", "pw": DEFAULT_HASH}])
    db.subjects.insert_many([{"_id": x, "id": x} for x in X])
    books = [(1, "Introduction to Algorithms", "Cormen", 5, 4), (2, "Database System Concepts", "Silberschatz", 4, 3), (3, "Operating System Concepts", "Galvin", 6, 6),
             (4, "Computer Networks", "Tanenbaum", 3, 3), (5, "Let Us C", "Kanetkar", 8, 8)]
    db.books.insert_many([{"_id": i, "id": i, "title": ti, "author": au, "total": to, "copies": co} for i, ti, au, to, co in books])
    db.issues.insert_many([{"_id": 1, "id": 1, "bookId": 1, "sid": 1, "issued": d(-20), "due": d(-6)},
                           {"_id": 2, "id": 2, "bookId": 2, "sid": 1, "issued": d(-3), "due": d(11)}])
    db.assigns.insert_many([
        {"_id": 1, "id": 1, "title": "ER diagram for a hostel system", "sub": "DBMS", "due": d(5), "subs": {}},
        {"_id": 2, "id": 2, "title": "Process scheduling worksheet", "sub": "OS", "due": d(-2), "subs": {}},
        {"_id": 3, "id": 3, "title": "Linked list implementation", "sub": "DSA", "due": "", "subs": {}}])
    db.exams.insert_many([
        {"_id": 1, "id": 1, "title": "Mid-term 1", "sub": "DSA", "date": d(-12), "max": 30, "marks": {"1": 26, "2": 29, "3": 21, "4": 28}, "hall": {"1": 1, "2": 1, "3": 1, "4": 1}},
        {"_id": 2, "id": 2, "title": "Mid-term 1", "sub": "DBMS", "date": d(-10), "max": 30, "marks": {"1": 24, "2": 27, "4": 29}, "hall": {"1": 1, "2": 1, "3": 0, "4": 1}},
        {"_id": 3, "id": 3, "title": "Mid-term 2", "sub": "OS", "date": d(6), "max": 30, "marks": {}, "hall": {}}])
    db.announcements.insert_many([
        {"_id": 1, "id": 1, "title": "Library notice", "text": "Overdue books are fined Rs 5 per day. Please return them on time.", "date": d(-4), "by": "Prof. Rao"},
        {"_id": 2, "id": 2, "title": "OS Mid-term 2", "text": "The paper is on " + d(6) + ". Carry your ID card to the exam hall.", "date": d(-1), "by": "Prof. Rao"},
        {"_id": 3, "id": 3, "title": "Welcome to the new campus portal", "text": "Attendance, assignments, library and results are now in one place.", "date": d(0), "by": "Prof. Rao"}])
    now = datetime.now(timezone.utc)
    ago = lambda m: (now - timedelta(minutes=m)).isoformat()
    db.messages.insert_many([
        {"_id": 1, "id": 1, "role": "faculty", "uid": 1, "name": "Prof. Rao", "text": "Welcome to the DTC community. Ask your doubts here.", "ts": ago(45)},
        {"_id": 2, "id": 2, "role": "student", "uid": 2, "name": "Diya Verma", "text": "Sir, will the OS mid-term cover process scheduling?", "ts": ago(30)},
        {"_id": 3, "id": 3, "role": "faculty", "uid": 1, "name": "Prof. Rao", "text": "Yes, scheduling and synchronization are both included.", "ts": ago(20)}])


seed()

if __name__ == "__main__":
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG") == "1")
