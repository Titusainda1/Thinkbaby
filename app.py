import hashlib
import ipaddress
import os
import re
import secrets
import socket
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urljoin, urlsplit

import click
import requests
from bs4 import BeautifulSoup
from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__, instance_relative_config=True)
os.makedirs(app.instance_path, exist_ok=True)
app.config.update(
    DATABASE=os.environ.get(
        "THINKBABY_DATABASE",
        os.path.join(app.instance_path, "thinkbaby.sqlite3"),
    ),
    MAX_CONTENT_LENGTH=16 * 1024,
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("THINKBABY_HTTPS") == "1",
)
app.secret_key = os.environ.get("THINKBABY_SECRET_KEY") or secrets.token_hex(32)

REQUEST_TIMEOUT = (5, 15)
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_MESSAGE_LENGTH = 1000
LOGIN_WINDOW_SECONDS = 15 * 60
MAX_LOGIN_ATTEMPTS = 10
OWNER_USERNAMES = ("Titus", "TungTung")
ROLE_RANK = {
    "Member": 1,
    "Trial Mod": 2,
    "Moderator": 3,
    "Admin": 4,
    "Owner": 5,
}
ROLE_NAMES = tuple(ROLE_RANK)
ROLE_BADGES = {
    "Member": "",
    "Trial Mod": "🕒",
    "Moderator": "🛡️🛡️",
    "Admin": "⭐",
    "Owner": "👑",
}
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,24}$")
EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
DEFAULT_CHANNELS = (
    ("general", "General", "A cozy place to chat."),
    ("introductions", "Introductions", "Say hello to the community."),
    ("ideas", "Ideas", "Share ideas for Thinkbaby."),
)
CSS_URL_PATTERN = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
CSS_IMPORT_PATTERN = re.compile(r"(@import\s+)(['\"])(.*?)\2", re.IGNORECASE)
DUMMY_PASSWORD_HASH = generate_password_hash("not-a-real-password")


class ProxyError(ValueError):
    pass


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA busy_timeout = 10000")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    database = g.pop("db", None)
    if database is not None:
        database.close()


def init_db():
    database = get_db()
    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN
                ('Owner', 'Admin', 'Moderator', 'Trial Mod', 'Member')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            bio TEXT NOT NULL DEFAULT '',
            avatar_filename TEXT NOT NULL DEFAULT '',
            email TEXT,
            trial_mod_until TEXT
        );
        CREATE TABLE IF NOT EXISTS invitations (
            id INTEGER PRIMARY KEY,
            code_hash TEXT NOT NULL UNIQUE,
            created_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            used_by INTEGER REFERENCES users(id),
            used_at TEXT
        );
        CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            topic TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            channel_id INTEGER REFERENCES channels(id),
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            deleted_at TEXT,
            deleted_by INTEGER REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip_address TEXT PRIMARY KEY,
            attempts INTEGER NOT NULL,
            window_started REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS messages_created_idx ON messages(id);
        """
    )
    user_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(users)")
    }
    if "bio" not in user_columns:
        database.execute("ALTER TABLE users ADD COLUMN bio TEXT NOT NULL DEFAULT ''")
    if "avatar_filename" not in user_columns:
        database.execute(
            "ALTER TABLE users ADD COLUMN avatar_filename TEXT NOT NULL DEFAULT ''"
        )
    if "email" not in user_columns:
        database.execute("ALTER TABLE users ADD COLUMN email TEXT")
    if "trial_mod_until" not in user_columns:
        database.execute("ALTER TABLE users ADD COLUMN trial_mod_until TEXT")

    message_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(messages)")
    }
    if "channel_id" not in message_columns:
        database.execute(
            "ALTER TABLE messages ADD COLUMN channel_id INTEGER REFERENCES channels(id)"
        )

    for slug, name, topic in DEFAULT_CHANNELS:
        database.execute(
            "INSERT OR IGNORE INTO channels (slug, name, topic) VALUES (?, ?, ?)",
            (slug, name, topic),
        )
    general_id = database.execute(
        "SELECT id FROM channels WHERE slug = 'general'"
    ).fetchone()["id"]
    database.execute(
        "UPDATE messages SET channel_id = ? WHERE channel_id IS NULL", (general_id,)
    )
    database.execute(
        "UPDATE users SET avatar_filename = 'thinkbaby.png' "
        "WHERE username = ? COLLATE NOCASE AND avatar_filename = ''",
        ("Titus",),
    )
    database.execute(
        "UPDATE users SET avatar_filename = 'thinkbaby.png' "
        "WHERE avatar_filename = 'thinkbaby.gif'"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS messages_channel_created_idx "
        "ON messages(channel_id, id)"
    )
    database.commit()


with app.app_context():
    init_db()


def csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.before_request
def load_user_and_check_csrf():
    user_id = session.get("user_id")
    database = get_db()
    database.execute(
        """
        UPDATE users
        SET role = 'Member', trial_mod_until = NULL
        WHERE role = 'Trial Mod'
          AND (trial_mod_until IS NULL OR trial_mod_until <= ?)
        """,
        (datetime.now(timezone.utc).isoformat(timespec="seconds"),),
    )
    database.commit()
    g.user = (
        database.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user_id is not None
        else None
    )

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        expected = session.get("_csrf_token", "")
        if not supplied or not secrets.compare_digest(supplied, expected):
            abort(400, description="The form expired. Reload the page and try again.")


@app.context_processor
def add_template_helpers():
    return {"csrf_token": csrf_token, "role_badges": ROLE_BADGES}


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-src 'self'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'self'",
    )
    return response


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in first."), 401
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def staff_required(minimum_role):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if ROLE_RANK[g.user["role"]] < ROLE_RANK[minimum_role]:
                return jsonify(error="You do not have permission to do that."), 403
            return view(*args, **kwargs)

        return wrapped

    return decorate


def validate_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ProxyError("Enter a valid URL.") from exc

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ProxyError("Only complete HTTP or HTTPS URLs are supported.")
    if parsed.username is not None or parsed.password is not None:
        raise ProxyError("URLs containing usernames or passwords are not supported.")
    allowed_ports = {None, 80} if parsed.scheme == "http" else {None, 443}
    if port not in allowed_ports:
        raise ProxyError("Only the standard HTTP and HTTPS ports are supported.")

    host = parsed.hostname.rstrip(".")
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(info[4][0])
                for info in socket.getaddrinfo(
                    host,
                    port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            }
        except (OSError, ValueError) as exc:
            raise ProxyError("The host could not be resolved.") from exc
        if not addresses or any(not address.is_global for address in addresses):
            raise ProxyError("Requests to private or non-public network addresses are blocked.")
    else:
        if not literal_ip.is_global:
            raise ProxyError("Requests to private or non-public network addresses are blocked.")

    return url


def is_http_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    allowed_ports = {None, 80} if parsed.scheme == "http" else {None, 443}
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and port in allowed_ports
    )


def proxied_url(value, base_url):
    if not value or value.startswith("#"):
        return value

    absolute_url = urljoin(base_url, value.strip())
    if not is_http_url(absolute_url):
        return value
    return url_for("proxy", url=absolute_url)


def rewrite_css(css, base_url):
    def replace_url(match):
        rewritten = proxied_url(match.group(2), base_url)
        return "url({0}{1}{0})".format(match.group(1), rewritten)

    css = CSS_URL_PATTERN.sub(replace_url, css)
    return CSS_IMPORT_PATTERN.sub(
        lambda match: match.group(1)
        + match.group(2)
        + proxied_url(match.group(3), base_url)
        + match.group(2),
        css,
    )


def rewrite_html(content, base_url):
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup.find_all(True):
        for attribute in ("href", "src", "poster", "action"):
            value = tag.get(attribute)
            if isinstance(value, str):
                tag[attribute] = proxied_url(value, base_url)

        style = tag.get("style")
        if isinstance(style, str):
            tag["style"] = rewrite_css(style, base_url)

    for style_tag in soup.find_all("style"):
        if style_tag.string:
            style_tag.string.replace_with(rewrite_css(style_tag.string, base_url))

    return str(soup)


def fetch_page(url):
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        validate_url(current_url)
        try:
            upstream = requests.get(
                current_url,
                allow_redirects=False,
                headers={"User-Agent": "ThinkbabyProxy/1.0"},
                stream=True,
                timeout=REQUEST_TIMEOUT,
            )
        except requests.Timeout as exc:
            raise ProxyError("The request timed out.") from exc
        except requests.RequestException as exc:
            raise ProxyError("The target page could not be fetched.") from exc

        if upstream.status_code in {301, 302, 303, 307, 308}:
            location = upstream.headers.get("Location")
            upstream.close()
            if not location:
                raise ProxyError("The target returned an invalid redirect.")
            current_url = urljoin(current_url, location)
            continue

        try:
            body = bytearray()
            for chunk in upstream.iter_content(chunk_size=64 * 1024):
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ProxyError("The target page is larger than the 5 MB limit.")
            return (
                bytes(body),
                upstream.headers.get("Content-Type", ""),
                current_url,
                upstream.status_code,
            )
        except requests.Timeout as exc:
            raise ProxyError("The request timed out while reading the response.") from exc
        except requests.RequestException as exc:
            raise ProxyError("The target page could not be read.") from exc
        finally:
            upstream.close()

    raise ProxyError("The target redirected too many times.")


def message_dict(row, viewer_id, viewer_role):
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "role_badge": ROLE_BADGES[row["role"]],
        "profile_url": url_for("member_profile", username=row["username"]),
        "avatar_url": (
            url_for("static", filename="thinkbaby.png")
            if row["avatar_filename"] == "thinkbaby.png"
            else None
        ),
        "content": row["content"],
        "created_at": row["created_at"],
        "deleted": row["deleted_at"] is not None,
        "can_delete": (
            row["user_id"] == viewer_id
            or ROLE_RANK[viewer_role] >= ROLE_RANK["Moderator"]
        ),
    }


@app.get("/")
@login_required
def index():
    channels = get_db().execute(
        "SELECT id, slug, name, topic FROM channels ORDER BY id"
    ).fetchall()
    channel_slug = request.args.get("channel", "general")
    channel = next(
        (item for item in channels if item["slug"] == channel_slug),
        None,
    )
    if channel is None:
        abort(404)
    return render_template(
        "index.html",
        user=g.user,
        role_rank=ROLE_RANK[g.user["role"]],
        role_ranks=ROLE_RANK,
        role_names=ROLE_NAMES,
        role_badges=ROLE_BADGES,
        channels=channels,
        channel=channel,
    )


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        bio = request.form.get("bio", "").strip()
        if len(bio) > 280:
            flash("Your bio must be 280 characters or fewer.", "error")
        else:
            get_db().execute(
                "UPDATE users SET bio = ? WHERE id = ?", (bio, g.user["id"])
            )
            get_db().commit()
            flash("Your profile has been updated.", "success")
            return redirect(url_for("profile"))
    profile_user = get_db().execute(
        "SELECT id, username, role, bio, avatar_filename, created_at "
        "FROM users WHERE id = ?",
        (g.user["id"],),
    ).fetchone()
    return render_template("profile.html", profile_user=profile_user, editable=True)


@app.get("/members/<username>")
@login_required
def member_profile(username):
    profile_user = get_db().execute(
        "SELECT id, username, role, bio, avatar_filename, created_at "
        "FROM users WHERE username = ? COLLATE NOCASE",
        (username,),
    ).fetchone()
    if profile_user is None:
        abort(404)
    return render_template(
        "profile.html",
        profile_user=profile_user,
        editable=profile_user["id"] == g.user["id"],
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        ip_address = request.remote_addr or "unknown"
        database = get_db()
        now = time.time()
        attempt = database.execute(
            "SELECT attempts, window_started FROM login_attempts WHERE ip_address = ?",
            (ip_address,),
        ).fetchone()
        if (
            attempt is not None
            and now - attempt["window_started"] < LOGIN_WINDOW_SECONDS
            and attempt["attempts"] >= MAX_LOGIN_ATTEMPTS
        ):
            error = "Too many sign-in attempts. Try again in 15 minutes."
        else:
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = database.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
            password_hash = user["password_hash"] if user else DUMMY_PASSWORD_HASH
            if user is not None and check_password_hash(password_hash, password):
                database.execute("DELETE FROM login_attempts WHERE ip_address = ?", (ip_address,))
                database.commit()
                session.clear()
                session["user_id"] = user["id"]
                session.permanent = True
                return redirect(url_for("index"))

            if attempt is None or now - attempt["window_started"] >= LOGIN_WINDOW_SECONDS:
                database.execute(
                    "INSERT OR REPLACE INTO login_attempts VALUES (?, 1, ?)",
                    (ip_address, now),
                )
            else:
                database.execute(
                    "UPDATE login_attempts SET attempts = attempts + 1 WHERE ip_address = ?",
                    (ip_address,),
                )
            database.commit()
            error = "Username or password is incorrect."
    return render_template("auth.html", mode="login", error=error)


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("index"))
    error = None
    invite_code = request.values.get("invite", "").strip()
    email = request.values.get("email", "").strip().lower()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not USERNAME_PATTERN.fullmatch(username):
            error = "Usernames must be 3–24 letters, numbers, or underscores."
        elif username.casefold() in {name.casefold() for name in OWNER_USERNAMES}:
            error = "That username is reserved for owner setup."
        elif len(password) < 12:
            error = "Use a password with at least 12 characters."
        elif email and (
            len(email) > 254 or not EMAIL_PATTERN.fullmatch(email)
        ):
            error = "Enter a valid email address or leave it blank."
        else:
            database = get_db()
            try:
                database.execute("BEGIN IMMEDIATE")
                invitation = None
                if invite_code:
                    invitation = database.execute(
                        "SELECT id FROM invitations "
                        "WHERE code_hash = ? AND used_by IS NULL",
                        (hashlib.sha256(invite_code.encode("utf-8")).hexdigest(),),
                    ).fetchone()
                if invite_code and invitation is None:
                    database.rollback()
                    error = "That invitation is invalid or has already been used."
                else:
                    cursor = database.execute(
                        "INSERT INTO users (username, password_hash, role, email) "
                        "VALUES (?, ?, 'Member', ?)",
                        (username, generate_password_hash(password), email or None),
                    )
                    if invitation is not None:
                        database.execute(
                            "UPDATE invitations SET used_by = ?, "
                            "used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                            "WHERE id = ?",
                            (cursor.lastrowid, invitation["id"]),
                        )
                    database.commit()
                    session.clear()
                    session["user_id"] = cursor.lastrowid
                    session.permanent = True
                    return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                database.rollback()
                error = "That username is already taken."
    return render_template(
        "auth.html",
        mode="register",
        error=error,
        invite_code=invite_code,
        email=email,
    )


@app.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/proxy")
@login_required
def proxy():
    target_url = request.args.get("url", "").strip()
    try:
        validate_url(target_url)
        body, content_type, final_url, status_code = fetch_page(target_url)
    except ProxyError as exc:
        return Response(str(exc), status=400, content_type="text/plain; charset=utf-8")

    if "text/html" in content_type.lower():
        return Response(
            rewrite_html(body, final_url),
            status=status_code,
            content_type="text/html; charset=utf-8",
        )
    if "text/css" in content_type.lower():
        css = body.decode("utf-8", errors="replace")
        return Response(
            rewrite_css(css, final_url),
            status=status_code,
            content_type="text/css; charset=utf-8",
        )
    return Response(
        body,
        status=status_code,
        content_type=content_type or "application/octet-stream",
    )


@app.get("/api/messages")
@login_required
def get_messages():
    channel_slug = request.args.get("channel", "general")
    channel = get_db().execute(
        "SELECT id FROM channels WHERE slug = ?", (channel_slug,)
    ).fetchone()
    if channel is None:
        return jsonify(error="Channel not found."), 404
    rows = get_db().execute(
        """
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename,
               messages.content, messages.created_at, messages.deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        WHERE messages.channel_id = ?
        ORDER BY messages.id DESC LIMIT 100
        """,
        (channel["id"],),
    ).fetchall()
    return jsonify(
        messages=[
            message_dict(row, g.user["id"], g.user["role"])
            for row in reversed(rows)
        ]
    )


@app.post("/api/messages")
@login_required
def send_message():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Message text is required."), 400
    content = data.get("content")
    channel_slug = data.get("channel", "general")
    if not isinstance(content, str):
        return jsonify(error="Message text is required."), 400
    if not isinstance(channel_slug, str):
        return jsonify(error="Choose a valid channel."), 400
    content = content.strip()
    if not content or len(content) > MAX_MESSAGE_LENGTH:
        return jsonify(error="Messages must be 1–1000 characters."), 400

    database = get_db()
    channel = database.execute(
        "SELECT id FROM channels WHERE slug = ?", (channel_slug,)
    ).fetchone()
    if channel is None:
        return jsonify(error="Channel not found."), 404
    cursor = database.execute(
        "INSERT INTO messages (user_id, channel_id, content) VALUES (?, ?, ?)",
        (g.user["id"], channel["id"], content),
    )
    database.commit()
    row = database.execute(
        """
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename,
               messages.content, messages.created_at, messages.deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        WHERE messages.id = ?
        """,
        (cursor.lastrowid,),
    ).fetchone()
    return jsonify(message=message_dict(row, g.user["id"], g.user["role"])), 201


@app.delete("/api/messages/<int:message_id>")
@login_required
def delete_message(message_id):
    database = get_db()
    row = database.execute(
        "SELECT user_id, deleted_at FROM messages WHERE id = ?",
        (message_id,),
    ).fetchone()
    if row is None:
        return jsonify(error="Message not found."), 404
    may_moderate = ROLE_RANK[g.user["role"]] >= ROLE_RANK["Moderator"]
    if row["user_id"] != g.user["id"] and not may_moderate:
        return jsonify(error="You cannot remove that message."), 403
    if row["deleted_at"] is None:
        database.execute(
            """
            UPDATE messages
            SET content = '[message removed]',
                deleted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                deleted_by = ?
            WHERE id = ?
            """,
            (g.user["id"], message_id),
        )
        database.commit()
    return "", 204


@app.get("/api/staff")
@staff_required("Trial Mod")
def list_staff():
    rows = get_db().execute(
        "SELECT id, username, role, trial_mod_until "
        "FROM users ORDER BY username COLLATE NOCASE"
    ).fetchall()
    return jsonify(users=[dict(row) for row in rows])


@app.post("/api/roles")
@staff_required("Trial Mod")
def update_role():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a valid username and role."), 400
    username = data.get("username")
    role = data.get("role")
    if not isinstance(username, str) or role not in ROLE_NAMES or role == "Owner":
        return jsonify(error="Choose a valid username and non-owner role."), 400
    actor_rank = ROLE_RANK[g.user["role"]]
    if actor_rank < ROLE_RANK["Admin"]:
        return jsonify(error="Your role panel cannot assign roles."), 403

    database = get_db()
    target = database.execute(
        "SELECT id, role FROM users WHERE username = ? COLLATE NOCASE",
        (username.strip(),),
    ).fetchone()
    if target is None:
        return jsonify(error="User not found."), 404
    if target["role"] == "Owner" or ROLE_RANK[target["role"]] >= actor_rank:
        return jsonify(error="You can only manage users below your role."), 403
    if ROLE_RANK[role] >= actor_rank:
        return jsonify(error="You cannot assign a role equal to or above your own."), 403
    trial_mod_until = None
    if role == "Trial Mod":
        days = data.get("days")
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 7:
            return jsonify(error="Trial moderator time must be 1–7 days."), 400
        trial_mod_until = (
            datetime.now(timezone.utc) + timedelta(days=days)
        ).isoformat(timespec="seconds")

    database.execute(
        "UPDATE users SET role = ?, trial_mod_until = ? WHERE id = ?",
        (role, trial_mod_until, target["id"]),
    )
    database.commit()
    return jsonify(username=username.strip(), role=role)


@app.delete("/api/users/<int:user_id>/messages")
@staff_required("Admin")
def clear_user_messages(user_id):
    database = get_db()
    target = database.execute(
        "SELECT id, username, role FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if target is None:
        return jsonify(error="User not found."), 404
    actor_rank = ROLE_RANK[g.user["role"]]
    if target["role"] == "Owner" or ROLE_RANK[target["role"]] >= actor_rank:
        return jsonify(error="You can only manage users below your role."), 403
    database.execute(
        """
        UPDATE messages
        SET content = '[message removed]',
            deleted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
            deleted_by = ?
        WHERE user_id = ? AND deleted_at IS NULL
        """,
        (g.user["id"], target["id"]),
    )
    database.commit()
    return jsonify(username=target["username"]), 200


@app.post("/api/invitations")
@staff_required("Admin")
def create_invitation():
    code = secrets.token_urlsafe(24)
    get_db().execute(
        "INSERT INTO invitations (code_hash, created_by) VALUES (?, ?)",
        (hashlib.sha256(code.encode("utf-8")).hexdigest(), g.user["id"]),
    )
    get_db().commit()
    return jsonify(code=code, registration_url=url_for("register", invite=code)), 201


@app.cli.command("init-owners")
def init_owners():
    """Create the configured owner accounts using private password prompts."""
    database = get_db()
    existing_rows = database.execute(
        "SELECT username, role FROM users WHERE username COLLATE NOCASE IN (?, ?)",
        OWNER_USERNAMES,
    ).fetchall()
    existing = {row["username"].casefold(): row["role"] for row in existing_rows}
    if any(role != "Owner" for role in existing.values()):
        raise click.ClickException(
            "An owner username belongs to a non-owner account. Resolve it first."
        )

    missing_owners = [
        username for username in OWNER_USERNAMES
        if username.casefold() not in existing
    ]
    if not missing_owners:
        click.echo("Thinkbaby owner accounts are already initialized.")
        return

    accounts = []
    for username in missing_owners:
        password = click.prompt(
            "Set a password for " + username,
            hide_input=True,
            confirmation_prompt=True,
        )
        if len(password) < 12:
            raise click.ClickException("Owner passwords must be at least 12 characters.")
        accounts.append((username, generate_password_hash(password), "Owner"))

    try:
        database.execute("BEGIN IMMEDIATE")
        database.executemany(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            accounts,
        )
        database.execute(
            "UPDATE users SET avatar_filename = 'thinkbaby.png' "
            "WHERE username = ? COLLATE NOCASE AND avatar_filename = ''",
            ("Titus",),
        )
        database.commit()
    except sqlite3.IntegrityError as exc:
        database.rollback()
        raise click.ClickException("Could not create the owner accounts.") from exc
    click.echo("Created owner account(s): " + ", ".join(missing_owners))


@app.cli.command("reset-owner-password")
@click.option(
    "--username",
    type=click.Choice(OWNER_USERNAMES, case_sensitive=False),
    prompt="Owner username",
)
def reset_owner_password(username):
    """Set an owner's password using a hidden interactive prompt."""
    database = get_db()
    owner = database.execute(
        "SELECT id, username FROM users "
        "WHERE username = ? COLLATE NOCASE AND role = 'Owner'",
        (username,),
    ).fetchone()
    if owner is None:
        raise click.ClickException("That owner account does not exist.")

    password = click.prompt(
        "New password",
        hide_input=True,
        confirmation_prompt=True,
    )
    if len(password) < 12:
        raise click.ClickException("Owner passwords must be at least 12 characters.")

    database.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (generate_password_hash(password), owner["id"]),
    )
    database.commit()
    click.echo("Updated the password for owner account " + owner["username"] + ".")


@app.cli.command("generate-secret")
def generate_secret():
    """Print a strong secret key for THINKBABY_SECRET_KEY."""
    click.echo(secrets.token_hex(32))


if __name__ == "__main__":
    app.run(host="127.0.0.1", debug=False)
