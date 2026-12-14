import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

INDEX = Path(__file__).with_name("index.html")
FONTS = Path(__file__).with_name("fonts")
MAX_BODY = 5 * 1024 * 1024
IMAGE_TYPES = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
ICON_PREFIX = "data:image/png;base64,"
MAX_ICON = 500_000
MAX_DESCRIPTION = 2000
MAX_NAME = 20
MAX_AWAY_DAYS = 3650
HEARTS = ("<2", "3<")
ORIGINAL_PEOPLE = ["Jens" + HEARTS[0], "Lilla" + HEARTS[1]]
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    assignees TEXT NOT NULL,
    due TEXT,
    every_days INTEGER,
    icon TEXT,
    last_done TEXT,
    last_by TEXT,
    description TEXT NOT NULL DEFAULT '',
    turn TEXT,
    no_pause INTEGER NOT NULL DEFAULT 0,
    paused_from TEXT
);
CREATE TABLE IF NOT EXISTS done (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    title TEXT NOT NULL,
    who TEXT NOT NULL,
    day TEXT NOT NULL,
    icon TEXT
);
CREATE TABLE IF NOT EXISTS faces (
    name TEXT PRIMARY KEY,
    icon TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drawings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author TEXT NOT NULL,
    mime TEXT NOT NULL,
    image BLOB NOT NULL,
    shown INTEGER NOT NULL DEFAULT 0
);
"""


class NotFound(Exception):
    pass


def reply(data, status=200, headers=None):
    return status, json.dumps(data).encode(), "application/json", headers or {}


def clean_name(value):
    if not isinstance(value, str):
        raise ValueError("name")
    name = " ".join(value.split())
    for heart in HEARTS:
        name = name.removesuffix(heart).strip()
    if not 0 < len(name) <= MAX_NAME:
        raise ValueError("name")
    return name


def has_data(db):
    tables = ("tasks", "done", "faces", "drawings")
    return any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in tables)


def clean_icon(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.startswith(ICON_PREFIX) or len(value) > MAX_ICON:
        raise ValueError("icon")
    return value


def shifted(due, start, end):
    days = max(0, (date.fromisoformat(end) - date.fromisoformat(start)).days)
    return (date.fromisoformat(due) + timedelta(days=days)).isoformat()


def local_today():
    try:
        zone = ZoneInfo(os.environ.get("TIMEZONE", "Europe/Copenhagen"))
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return datetime.now(zone).date()


def ics_text(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def ics_fold(line):
    data = line.encode()
    parts = []
    while len(data) > 75:
        cut = 75 if not parts else 74
        while cut and (data[cut] & 0xC0) == 0x80:
            cut -= 1
        parts.append(data[:cut])
        data = data[cut:]
    parts.append(data)
    return "\r\n ".join(part.decode() for part in parts)


def calendar(tasks, name, today):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Hjem<3//DA",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_text(name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    for task in tasks:
        due = date.fromisoformat(task["due"])
        late = due < today
        day = today if late else due
        who = (
            f"På skift, {task['turn']} har tur" if task["turn"]
            else "Ansvarlig: " + " og ".join(task["assignees"]) if task["assignees"]
            else "Ingen ansvarlig"
        )
        details = [who]
        if late:
            details.append(f"Skulle have været klaret {due.isoformat()}")
        if task["description"]:
            details.append(task["description"])
        lines += [
            "BEGIN:VEVENT",
            f"UID:task-{task['id']}@rent-hjem",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{ics_text(('Forsinket: ' if late else '') + task['title'])}",
            f"DESCRIPTION:{ics_text(chr(10).join(details))}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(ics_fold(line) + "\r\n" for line in lines).encode()


def parse_date(value):
    if not isinstance(value, str):
        raise ValueError("date")
    return date.fromisoformat(value)


class Server(ThreadingHTTPServer):
    def __init__(self, address, db_path, password, people=None):
        super().__init__(address, Handler)
        self.db_path = db_path
        self.pinned = people
        self.password = password.encode()
        self.token = hmac.new(self.password, b"rent-hjem", sha256).hexdigest()
        with self.db() as db:
            had_history = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'done'").fetchone()
            db.executescript(SCHEMA)
            columns = [column["name"] for column in db.execute("PRAGMA table_info(tasks)")]
            if "description" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN description TEXT NOT NULL DEFAULT ''")
            if "turn" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN turn TEXT")
            if "no_pause" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN no_pause INTEGER NOT NULL DEFAULT 0")
            if "paused_from" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN paused_from TEXT")
            if not had_history:
                db.execute(
                    "INSERT INTO done (task_id, title, who, day)"
                    " SELECT id, title, last_by, last_done FROM tasks WHERE last_done IS NOT NULL AND last_by IS NOT NULL"
                )
            db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('calendar', ?)", (secrets.token_urlsafe(24),)
            )
            if people is None and not self.people(db) and has_data(db):
                self.name_people(db, ORIGINAL_PEOPLE)

    def people(self, db):
        if self.pinned:
            return self.pinned
        row = db.execute("SELECT value FROM settings WHERE key = 'people'").fetchone()
        return json.loads(row["value"]) if row else []

    def name_people(self, db, people):
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('people', ?)", (json.dumps(people),))

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            response = self.route()
        except NotFound:
            response = reply({"error": "not found"}, 404)
        except ValueError as error:
            response = reply({"error": str(error)}, 400)
        status, body, content_type, headers = response
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", len(body))
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_PUT = do_DELETE = do_GET

    def route(self):
        app = self.server
        url = urlsplit(self.path)
        target = self.command, url.path.strip("/").split("/")
        match target:
            case "GET", [""]:
                return 200, INDEX.read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-cache"}
            case "GET", ["font.woff2" | "cute.woff2" as name]:
                font = FONTS / {"font.woff2": "pixelify-sans.woff2", "cute.woff2": "chewy.woff2"}[name]
                return 200, font.read_bytes(), "font/woff2", {"Cache-Control": "public, max-age=31536000"}
            case "POST", ["api", "login"]:
                return self.login()
            case "GET", ["calendar", token, feed]:
                return self.calendar_feed(token, feed)
        if not self.authed():
            return reply({"error": "unauthorized"}, 401)
        with app.db() as db:
            self.settle(db)
            match target:
                case "POST", ["api", "setup"]:
                    return self.set_names(db)
                case "GET", ["api", "state"]:
                    return reply({
                        "people": app.people(db),
                        "tasks": [
                            {**dict(row), "assignees": json.loads(row["assignees"]), "no_pause": bool(row["no_pause"])}
                            for row in db.execute("SELECT * FROM tasks ORDER BY due IS NULL, due, id")
                        ],
                        "away": self.away(db),
                        "drawings": [dict(row) for row in db.execute("SELECT id, author FROM drawings ORDER BY id DESC")],
                        "faces": {row["name"]: row["icon"] for row in db.execute("SELECT name, icon FROM faces")},
                        "calendar": self.calendar_token(db),
                        "history": [
                            dict(row)
                            for row in db.execute(
                                "SELECT id, task_id, title, who, day, icon FROM done ORDER BY day DESC, id DESC LIMIT 100"
                            )
                        ],
                        "done_count": db.execute("SELECT COUNT(*) FROM done").fetchone()[0],
                    })
                case "POST", ["api", "calendar", "reset"]:
                    db.execute("UPDATE settings SET value = ? WHERE key = 'calendar'", (secrets.token_urlsafe(24),))
                    return reply({"calendar": self.calendar_token(db)})
                case "POST", ["api", "tasks"]:
                    cursor = db.execute(
                        "INSERT INTO tasks (title, assignees, due, every_days, icon, description, turn, no_pause)"
                        " VALUES (:title, :assignees, :due, :every_days, :icon, :description, :turn, :no_pause)",
                        self.task_fields(db),
                    )
                    return reply({"id": cursor.lastrowid})
                case "PUT", ["api", "tasks", task_id]:
                    db.execute(
                        "UPDATE tasks SET title = :title, assignees = :assignees, due = :due, every_days = :every_days,"
                        " icon = :icon, description = :description, turn = :turn, no_pause = :no_pause,"
                        " paused_from = CASE WHEN :no_pause = 0 AND due IS :due THEN paused_from END WHERE id = :id",
                        {**self.task_fields(db), "id": int(task_id)},
                    )
                    return reply({})
                case "DELETE", ["api", "tasks", task_id]:
                    db.execute(
                        "UPDATE done SET icon = (SELECT icon FROM tasks WHERE id = ?), task_id = NULL WHERE task_id = ?",
                        (int(task_id), int(task_id)),
                    )
                    db.execute("DELETE FROM tasks WHERE id = ?", (int(task_id),))
                    return reply({})
                case "POST", ["api", "tasks", task_id, "complete"]:
                    return reply(self.complete(db, int(task_id)))
                case "POST", ["api", "away"]:
                    return reply(self.leave(db))
                case "POST", ["api", "away", "end"]:
                    self.come_home(db, parse_date(self.json_body().get("today")))
                    return reply({})
                case "PUT", ["api", "faces"]:
                    data = self.json_body()
                    who, icon = data.get("who"), clean_icon(data.get("icon"))
                    if who not in app.people(db):
                        raise ValueError("who")
                    if icon:
                        db.execute("INSERT OR REPLACE INTO faces (name, icon) VALUES (?, ?)", (who, icon))
                    else:
                        db.execute("DELETE FROM faces WHERE name = ?", (who,))
                    return reply({})
                case "POST", ["api", "drawings"]:
                    author = parse_qs(url.query).get("author", [""])[0]
                    image = self.body()
                    mime = next((mime for magic, mime in IMAGE_TYPES.items() if image.startswith(magic)), None)
                    if author not in app.people(db) or not mime:
                        raise ValueError("drawing")
                    cursor = db.execute(
                        "INSERT INTO drawings (author, mime, image) VALUES (?, ?, ?)", (author, mime, image)
                    )
                    return reply({"id": cursor.lastrowid})
                case "GET", ["api", "drawings", drawing_id]:
                    row = db.execute("SELECT mime, image FROM drawings WHERE id = ?", (int(drawing_id),)).fetchone()
                    if not row:
                        raise NotFound
                    return 200, row["image"], row["mime"], {"Cache-Control": "private, max-age=31536000, immutable"}
                case "DELETE", ["api", "drawings", drawing_id]:
                    db.execute("DELETE FROM drawings WHERE id = ?", (int(drawing_id),))
                    return reply({})
        raise NotFound

    def set_names(self, db):
        app = self.server
        if app.pinned or app.people(db):
            raise ValueError("the names are already set")
        data = self.json_body()
        names = [clean_name(data.get(key)) for key in ("first", "second")]
        if names[0].casefold() == names[1].casefold():
            raise ValueError("the two names must differ")
        people = [name + heart for name, heart in zip(names, HEARTS)]
        app.name_people(db, people)
        return reply({"people": people})

    def away(self, db):
        row = db.execute("SELECT value FROM settings WHERE key = 'away'").fetchone()
        return json.loads(row["value"]) if row else None

    def leave(self, db):
        data = self.json_body()
        today, until = parse_date(data.get("today")), parse_date(data.get("until"))
        if not 0 < (until - today).days <= MAX_AWAY_DAYS:
            raise ValueError("until")
        self.come_home(db, today)
        db.execute("UPDATE tasks SET paused_from = ? WHERE due IS NOT NULL AND no_pause = 0", (today.isoformat(),))
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('away', ?)",
            (json.dumps({"from": today.isoformat(), "until": until.isoformat()}),),
        )
        return {}

    def come_home(self, db, today):
        away = self.away(db)
        if not away:
            return
        end = min(today.isoformat(), away["until"])
        for task in db.execute("SELECT id, due, paused_from FROM tasks WHERE paused_from IS NOT NULL").fetchall():
            db.execute(
                "UPDATE tasks SET due = ?, paused_from = NULL WHERE id = ?",
                (shifted(task["due"], task["paused_from"], end), task["id"]),
            )
        db.execute("DELETE FROM settings WHERE key = 'away'")

    def settle(self, db):
        away = self.away(db)
        if away and away["until"] <= local_today().isoformat():
            self.come_home(db, local_today())

    def calendar_token(self, db):
        return db.execute("SELECT value FROM settings WHERE key = 'calendar'").fetchone()["value"]

    def calendar_feed(self, token, feed):
        with self.server.db() as db:
            people = self.server.people(db)
            feeds = {"alle.ics": None, **{f"{index + 1}.ics": name for index, name in enumerate(people)}}
            if not hmac.compare_digest(token.encode(), self.calendar_token(db).encode()) or feed not in feeds:
                raise NotFound
            self.settle(db)
            away = self.away(db)
            tasks = [
                {
                    **dict(row),
                    "assignees": json.loads(row["assignees"]),
                    "due": shifted(row["due"], row["paused_from"], away["until"]) if row["paused_from"] else row["due"],
                }
                for row in db.execute("SELECT * FROM tasks WHERE due IS NOT NULL ORDER BY due, id")
            ]
        who = feeds[feed]
        if who:
            tasks = [task for task in tasks if (task["turn"] == who if task["turn"] else who in task["assignees"])]
        name = f"Hjem<3: {who}" if who else "Hjem<3"
        return 200, calendar(tasks, name, local_today()), "text/calendar; charset=utf-8", {"Cache-Control": "no-cache"}

    def authed(self):
        cookies = dict(
            part.strip().split("=", 1) for part in self.headers.get("Cookie", "").split(";") if "=" in part
        )
        return hmac.compare_digest(cookies.get("auth", "").encode(), self.server.token.encode())

    def login(self):
        password = self.json_body().get("password")
        if not isinstance(password, str) or not hmac.compare_digest(password.encode(), self.server.password):
            time.sleep(1)
            return reply({"error": "wrong password"}, 403)
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        cookie = f"auth={self.server.token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000{secure}"
        return reply({}, headers={"Set-Cookie": cookie})

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= MAX_BODY:
            raise ValueError("body too large")
        return self.rfile.read(length)

    def json_body(self):
        data = json.loads(self.body())
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def task_fields(self, db):
        data = self.json_body()
        people = self.server.people(db)
        title, assignees, every_days = data.get("title"), data.get("assignees"), data.get("every_days")
        if not isinstance(title, str) or not 0 < len(title.strip()) <= 200:
            raise ValueError("title")
        if not isinstance(assignees, list) or any(name not in people for name in assignees):
            raise ValueError("assignees")
        due = None if data.get("due") is None else parse_date(data["due"]).isoformat()
        if every_days is not None and (type(every_days) is not int or not 1 <= every_days <= 3650 or not due):
            raise ValueError("every_days")
        icon = clean_icon(data.get("icon"))
        description = data.get("description", "")
        if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
            raise ValueError("description")
        turn = data.get("turn")
        if turn is not None:
            if turn not in people:
                raise ValueError("turn")
            assignees = people
        no_pause = data.get("no_pause", False)
        if type(no_pause) is not bool:
            raise ValueError("no_pause")
        return {
            "title": title.strip(),
            "assignees": json.dumps([name for name in people if name in assignees]),
            "due": due,
            "every_days": every_days,
            "icon": icon,
            "description": description.strip(),
            "turn": turn,
            "no_pause": int(no_pause),
        }

    def complete(self, db, task_id):
        data = self.json_body()
        who, today = data.get("who"), parse_date(data.get("today"))
        people = self.server.people(db)
        if who not in people:
            raise ValueError("who")
        task = db.execute("SELECT title, due, every_days, turn, icon FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            raise NotFound
        once = task["due"] and not task["every_days"]
        db.execute(
            "INSERT INTO done (task_id, title, who, day, icon) VALUES (?, ?, ?, ?, ?)",
            (None if once else task_id, task["title"], who, today.isoformat(), task["icon"] if once else None),
        )
        if once:
            db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        else:
            next_due = (today + timedelta(days=task["every_days"])).isoformat() if task["every_days"] else None
            next_turn = next(name for name in people if name != who) if task["turn"] else None
            db.execute(
                "UPDATE tasks SET due = ?, last_done = ?, last_by = ?, turn = ?, paused_from = NULL WHERE id = ?",
                (next_due, today.isoformat(), who, next_turn, task_id),
            )
        drawing = db.execute(
            "SELECT id, author FROM drawings WHERE author != ? ORDER BY shown, RANDOM() LIMIT 1", (who,)
        ).fetchone()
        if drawing:
            db.execute("UPDATE drawings SET shown = shown + 1 WHERE id = ?", (drawing["id"],))
        return {"drawing": dict(drawing) if drawing else None}


if __name__ == "__main__":
    db_path = Path(os.environ.get("DB", "data/app.db"))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    people = os.environ.get("PEOPLE")
    if people is not None:
        people = [name.strip() for name in people.split(",")]
        if len(people) != 2 or not all(people):
            raise SystemExit("PEOPLE must be exactly two comma-separated names")
    address = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))
    Server(address, db_path, os.environ.get("PASSWORD", "blibblab"), people).serve_forever()
