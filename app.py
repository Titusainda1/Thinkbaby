import hashlib
import io
import ipaddress
import os
import re
import secrets
import socket
import sqlite3
import time
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urljoin, urlsplit

import click
import requests
from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError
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
    send_from_directory,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__, instance_relative_config=True)
os.makedirs(app.instance_path, exist_ok=True)
app.config.update(
    DATABASE=os.environ.get(
        "THINKBABY_DATABASE",
        os.path.join(app.instance_path, "thinkbaby.sqlite3"),
    ),
    MAX_CONTENT_LENGTH=11 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("THINKBABY_HTTPS") == "1",
    UPLOAD_FOLDER=os.path.join(app.instance_path, "uploads"),
)
app.secret_key = os.environ.get("THINKBABY_SECRET_KEY") or secrets.token_hex(32)
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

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
            trial_mod_until TEXT,
            banner_filename TEXT NOT NULL DEFAULT '',
            custom_tag TEXT NOT NULL DEFAULT '',
            muted_until TEXT,
            banned_at TEXT,
            theme_color TEXT NOT NULL DEFAULT '#c084fc'
        );
        CREATE TABLE IF NOT EXISTS invitations (
            id INTEGER PRIMARY KEY,
            code_hash TEXT NOT NULL UNIQUE,
            created_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            used_by INTEGER REFERENCES users(id),
            used_at TEXT
        );
        CREATE TABLE IF NOT EXISTS warnings (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            staff_id INTEGER NOT NULL REFERENCES users(id),
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS moderation_actions (
            id INTEGER PRIMARY KEY,
            staff_id INTEGER NOT NULL REFERENCES users(id),
            target_id INTEGER NOT NULL REFERENCES users(id),
            action TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS shop_items (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            emoji TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            tag_color TEXT NOT NULL DEFAULT '#a8a8a8',
            is_premium INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS custom_emojis (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            filename TEXT NOT NULL,
            created_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS word_filters (
            id INTEGER PRIMARY KEY,
            word TEXT NOT NULL COLLATE NOCASE UNIQUE,
            added_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS dm_word_filters (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            channel_id INTEGER NOT NULL REFERENCES channels(id),
            word TEXT NOT NULL COLLATE NOCASE,
            UNIQUE(user_id, channel_id, word)
        );
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY,
            reporter_id INTEGER NOT NULL REFERENCES users(id),
            target_id INTEGER REFERENCES users(id),
            message_id INTEGER REFERENCES messages(id),
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            topic TEXT NOT NULL DEFAULT '',
            is_staff INTEGER NOT NULL DEFAULT 0,
            dm_user1 INTEGER REFERENCES users(id),
            dm_user2 INTEGER REFERENCES users(id)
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
    for column in (
        "banner_filename",
        "custom_tag",
        "custom_tag_color",
        "muted_until",
        "banned_at",
        "last_seen_at",
        "theme_color",
    ):
        if column not in user_columns:
            default = " TEXT"
            if column in {"banner_filename", "custom_tag"}:
                default = " TEXT NOT NULL DEFAULT ''"
            if column == "custom_tag_color":
                default = " TEXT NOT NULL DEFAULT '#a8a8a8'"
            if column == "theme_color":
                default = " TEXT NOT NULL DEFAULT '#c084fc'"
            database.execute(f"ALTER TABLE users ADD COLUMN {column}{default}")

    shop_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(shop_items)")
    }
    if "tag_color" not in shop_columns:
        database.execute(
            "ALTER TABLE shop_items ADD COLUMN tag_color TEXT NOT NULL DEFAULT '#a8a8a8'"
        )

    message_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(messages)")
    }
    if "channel_id" not in message_columns:
        database.execute(
            "ALTER TABLE messages ADD COLUMN channel_id INTEGER REFERENCES channels(id)"
        )

    channel_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(channels)")
    }
    if "is_staff" not in channel_columns:
        database.execute(
            "ALTER TABLE channels ADD COLUMN is_staff INTEGER NOT NULL DEFAULT 0"
        )
    for column in ("dm_user1", "dm_user2"):
        if column not in channel_columns:
            database.execute(
                f"ALTER TABLE channels ADD COLUMN {column} INTEGER REFERENCES users(id)"
            )
    database.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS channels_dm_pair_idx "
        "ON channels(dm_user1, dm_user2) WHERE dm_user1 IS NOT NULL"
    )

    for slug, name, topic in DEFAULT_CHANNELS:
        database.execute(
            "INSERT OR IGNORE INTO channels (slug, name, topic) VALUES (?, ?, ?)",
            (slug, name, topic),
        )
    database.execute(
        "INSERT OR IGNORE INTO channels (slug, name, topic, is_staff) "
        "VALUES ('staff', 'Staff', 'Private staff chat.', 1)"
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
    database.execute(
        """
        UPDATE users
        SET muted_until = NULL
        WHERE muted_until IS NOT NULL
          AND muted_until <= ?
        """,
        (datetime.now(timezone.utc).isoformat(timespec="seconds"),),
    )
    database.commit()
    g.user = (
        database.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user_id is not None
        else None
    )
    if g.user is not None:
        database.execute(
            "UPDATE users SET last_seen_at=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), g.user["id"]),
        )
        database.commit()
        g.user = database.execute(
            "SELECT * FROM users WHERE id=?", (g.user["id"],)
        ).fetchone()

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
        "custom_tag": row["custom_tag"] if "custom_tag" in row.keys() else "",
        "custom_tag_color": (
            row["custom_tag_color"] if "custom_tag_color" in row.keys() else "#a8a8a8"
        ),
        "profile_url": url_for("member_profile", username=row["username"]),
        "avatar_url": (
            url_for("static", filename="thinkbaby.png")
            if row["avatar_filename"] == "thinkbaby.png"
            else (
                url_for("uploaded_file", filename=row["avatar_filename"])
                if row["avatar_filename"]
                else None
            )
        ),
        "content": row["content"],
        "created_at": row["created_at"],
        "deleted": row["deleted_at"] is not None,
        "can_delete": (
            row["user_id"] == viewer_id
            or ROLE_RANK[viewer_role] >= ROLE_RANK["Trial Mod"]
        ),
    }


def accessible_channel(database, channel_slug, user_id, role):
    channel = database.execute(
        "SELECT id, slug, name, topic, is_staff, dm_user1, dm_user2 "
        "FROM channels WHERE slug = ?",
        (channel_slug,),
    ).fetchone()
    if channel is None:
        return None
    if channel["is_staff"] and ROLE_RANK[role] < ROLE_RANK["Trial Mod"]:
        return None
    if channel["dm_user1"] is not None and user_id not in {
        channel["dm_user1"], channel["dm_user2"]
    }:
        return None
    return channel


def contains_filtered_word(content, word):
    phrase_pattern = r"\s+".join(
        re.escape(part) for part in word.casefold().split()
    )
    return re.search(
        rf"(?<!\w){phrase_pattern}(?!\w)", content.casefold()
    ) is not None


@app.get("/")
@login_required
def index():
    database = get_db()
    channels = database.execute(
        """
        SELECT id, slug, name, topic, is_staff, dm_user1, dm_user2
        FROM channels
        WHERE (is_staff = 0 AND dm_user1 IS NULL AND dm_user2 IS NULL)
           OR (is_staff = 1 AND ? >= ?)
           OR dm_user1 = ? OR dm_user2 = ?
        ORDER BY id
        """,
        (
            ROLE_RANK[g.user["role"]],
            ROLE_RANK["Trial Mod"],
            g.user["id"],
            g.user["id"],
        ),
    ).fetchall()
    channel_slug = request.args.get("channel", "general")
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        abort(404)
    if channel["dm_user1"] is not None:
        other_id = (
            channel["dm_user2"]
            if channel["dm_user1"] == g.user["id"]
            else channel["dm_user1"]
        )
        other = database.execute(
            "SELECT username FROM users WHERE id = ?", (other_id,)
        ).fetchone()
        channel_name = f"DM with {other['username']}"
    else:
        channel_name = channel["name"]
    text_channels = [item for item in channels if item["dm_user1"] is None]
    dm_channels = [item for item in channels if item["dm_user1"] is not None]
    members = database.execute(
        "SELECT id, username FROM users WHERE id != ? AND banned_at IS NULL "
        "ORDER BY username COLLATE NOCASE",
        (g.user["id"],),
    ).fetchall()
    return render_template(
        "index.html",
        user=g.user,
        role_rank=ROLE_RANK[g.user["role"]],
        role_ranks=ROLE_RANK,
        role_names=ROLE_NAMES,
        role_badges=ROLE_BADGES,
        channels=text_channels,
        dm_channels=dm_channels,
        members=members,
        channel=channel,
        channel_name=channel_name,
    )


@app.get("/uploads/<path:filename>")
@login_required
def uploaded_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)


def save_profile_image(upload, prefix):
    if upload is None or not upload.filename:
        return None
    filename = secure_filename(upload.filename)
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in {"png", "jpg", "jpeg", "gif", "webp"}:
        return "invalid"
    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size > 5 * 1024 * 1024:
        return "large"
    stored_name = f"{prefix}-{uuid.uuid4().hex}.{extension}"
    upload.save(os.path.join(app.config["UPLOAD_FOLDER"], stored_name))
    return stored_name


@app.get("/shop")
@login_required
def shop():
    database = get_db()
    if database.execute("SELECT id FROM shop_items LIMIT 1").fetchone() is None:
        database.executemany(
            "INSERT INTO shop_items (name, emoji, description, is_premium) "
            "VALUES (?, ?, ?, ?)",
            (
                ("Cozy", "", "A calm pastel community tag.", 0),
                ("Stargazer", "", "For members who reach for more.", 0),
                ("Neon", "", "A bright, energetic profile tag.", 0),
                ("Premium", "", "Premium cosmetics — coming soon.", 1),
            ),
        )
        database.commit()
    items = database.execute(
        "SELECT id, name, emoji, description, tag_color, is_premium "
        "FROM shop_items ORDER BY is_premium, id"
    ).fetchall()
    return render_template(
        "shop.html",
        user=g.user,
        items=items,
        role_rank=ROLE_RANK[g.user["role"]],
        role_badges=ROLE_BADGES,
    )


@app.post("/api/shop/select")
@login_required
def select_shop_tag():
    data = request.get_json(silent=True) or {}
    item_id = data.get("item_id")
    if not isinstance(item_id, int):
        return jsonify(error="Choose a valid shop item."), 400
    item = get_db().execute(
        "SELECT name, emoji, tag_color, is_premium FROM shop_items WHERE id = ?", (item_id,)
    ).fetchone()
    if item is None:
        return jsonify(error="Shop item not found."), 404
    if item["is_premium"]:
        return jsonify(error="Premium is coming soon."), 409
    tag = item["name"]
    get_db().execute(
        "UPDATE users SET custom_tag=?, custom_tag_color=? WHERE id=?",
        (tag, item["tag_color"], g.user["id"]),
    )
    get_db().commit()
    return jsonify(tag=tag)


@app.post("/api/shop/items")
@staff_required("Owner")
def create_shop_item():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()[:30]
    description = str(data.get("description", "")).strip()[:160]
    tag_color = str(data.get("tag_color", "#a8a8a8")).strip()
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", tag_color):
        tag_color = "#a8a8a8"
    is_premium = 1 if data.get("is_premium") is True else 0
    if not name:
        return jsonify(error="A tag name is required."), 400
    cursor = get_db().execute(
        "INSERT INTO shop_items (name, emoji, description, tag_color, is_premium) "
        "VALUES (?, '', ?, ?, ?)",
        (name, description, tag_color, is_premium),
    )
    get_db().commit()
    return jsonify(id=cursor.lastrowid, name=name), 201


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        bio = request.form.get("bio", "").strip()
        if len(bio) > 280:
            flash("Your bio must be 280 characters or fewer.", "error")
        else:
            database = get_db()
            avatar = save_profile_image(request.files.get("avatar"), f"avatar-{g.user['id']}")
            banner = save_profile_image(request.files.get("banner"), f"banner-{g.user['id']}")
            if avatar == "invalid" or banner == "invalid":
                flash("Images must be PNG, JPG, JPEG, GIF, or WebP.", "error")
                return redirect(url_for("profile"))
            if avatar == "large" or banner == "large":
                flash("Images must be 5 MB or smaller.", "error")
                return redirect(url_for("profile"))
            updates = {"bio": bio}
            tag_color = request.form.get("tag_color", "#a8a8a8").strip()
            if re.fullmatch(r"#[0-9A-Fa-f]{6}", tag_color):
                updates["custom_tag_color"] = tag_color
            if isinstance(avatar, str):
                updates["avatar_filename"] = avatar
            if isinstance(banner, str):
                updates["banner_filename"] = banner
            for column, value in updates.items():
                database.execute(
                    f"UPDATE users SET {column} = ? WHERE id = ?",
                    (value, g.user["id"]),
                )
            get_db().commit()
            flash("Your profile has been updated.", "success")
            return redirect(url_for("profile"))
    profile_user = get_db().execute(
        "SELECT id, username, role, bio, avatar_filename, banner_filename, "
        "custom_tag, custom_tag_color, created_at "
        "FROM users WHERE id = ?",
        (g.user["id"],),
    ).fetchone()
    return render_template("profile.html", profile_user=profile_user, editable=True)


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        theme_color = request.form.get("theme_color", "").strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", theme_color):
            flash("Choose a valid accent color.", "error")
        else:
            get_db().execute(
                "UPDATE users SET theme_color = ? WHERE id = ?",
                (theme_color, g.user["id"]),
            )
            get_db().commit()
            flash("Your settings have been saved.", "success")
            return redirect(url_for("settings"))
    return render_template("settings.html", user=g.user)


@app.get("/members/<username>")
@login_required
def member_profile(username):
    profile_user = get_db().execute(
        "SELECT id, username, role, bio, avatar_filename, banner_filename, "
        "custom_tag, custom_tag_color, created_at "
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
            if user is not None and user["banned_at"] is not None:
                error = "This account has been banned."
            elif user is not None and check_password_hash(password_hash, password):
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
    database = get_db()
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    rows = database.execute(
        """
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename, users.custom_tag, users.custom_tag_color,
               messages.content, messages.created_at, messages.deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        WHERE messages.channel_id = ?
        ORDER BY messages.id DESC LIMIT 100
        """,
        (channel["id"],),
    ).fetchall()
    filtered_words = []
    if channel["dm_user1"] is not None:
        filtered_words = [
            row["word"].casefold()
            for row in database.execute(
                "SELECT word FROM dm_word_filters WHERE user_id = ? AND channel_id = ?",
                (g.user["id"], channel["id"]),
            ).fetchall()
        ]
    messages = []
    for row in reversed(rows):
        message = message_dict(row, g.user["id"], g.user["role"])
        if filtered_words and any(
            contains_filtered_word(row["content"], word) for word in filtered_words
        ):
            message["content"] = "[Message hidden by your DM word filter]"
            message["filtered"] = True
        messages.append(message)
    return jsonify(
        messages=messages
    )


@app.post("/api/messages")
@login_required
def send_message():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Message text is required."), 400
    if g.user["muted_until"] is not None:
        muted_until = g.user["muted_until"]
        try:
            if datetime.fromisoformat(muted_until) > datetime.now(timezone.utc):
                return jsonify(error="You are muted."), 403
        except ValueError:
            pass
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
    matching_filter = next(
        (
            row["word"]
            for row in database.execute("SELECT word FROM word_filters").fetchall()
            if contains_filtered_word(content, row["word"])
        ),
        None,
    )
    if matching_filter is not None:
        return jsonify(error=f"Your message contains a filtered word: {matching_filter}."), 400
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    cursor = database.execute(
        "INSERT INTO messages (user_id, channel_id, content) VALUES (?, ?, ?)",
        (g.user["id"], channel["id"], content),
    )
    database.commit()
    row = database.execute(
        """
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename, users.custom_tag, users.custom_tag_color,
               messages.content, messages.created_at, messages.deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        WHERE messages.id = ?
        """,
        (cursor.lastrowid,),
    ).fetchone()
    return jsonify(message=message_dict(row, g.user["id"], g.user["role"])), 201


@app.post("/api/dms")
@login_required
def create_direct_message():
    data = request.get_json(silent=True) or {}
    target_id = data.get("user_id") if isinstance(data, dict) else None
    if not isinstance(target_id, int) or isinstance(target_id, bool):
        return jsonify(error="Choose a member to message."), 400
    if target_id == g.user["id"]:
        return jsonify(error="You cannot start a DM with yourself."), 400
    target = get_db().execute(
        "SELECT id, username FROM users WHERE id = ? AND banned_at IS NULL",
        (target_id,),
    ).fetchone()
    if target is None:
        return jsonify(error="Member not found."), 404
    user_ids = sorted((g.user["id"], target["id"]))
    slug = f"dm-{user_ids[0]}-{user_ids[1]}"
    database = get_db()
    database.execute(
        """
        INSERT OR IGNORE INTO channels
            (slug, name, topic, dm_user1, dm_user2)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            slug,
            f"{g.user['username']} & {target['username']}",
            "Direct message",
            user_ids[0],
            user_ids[1],
        ),
    )
    database.commit()
    return jsonify(channel=slug, url=url_for("index", channel=slug)), 200


@app.get("/api/dms/<channel_slug>/filters")
@login_required
def list_dm_filters(channel_slug):
    channel = accessible_channel(
        get_db(), channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None or channel["dm_user1"] is None:
        return jsonify(error="Direct message not found."), 404
    words = get_db().execute(
        "SELECT id, word FROM dm_word_filters "
        "WHERE user_id = ? AND channel_id = ? ORDER BY word COLLATE NOCASE",
        (g.user["id"], channel["id"]),
    ).fetchall()
    return jsonify(words=[dict(row) for row in words])


@app.post("/api/dms/<channel_slug>/filters")
@login_required
def add_dm_filter(channel_slug):
    channel = accessible_channel(
        get_db(), channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None or channel["dm_user1"] is None:
        return jsonify(error="Direct message not found."), 404
    data = request.get_json(silent=True) or {}
    word = data.get("word", "") if isinstance(data, dict) else ""
    if not isinstance(word, str) or not word.strip() or len(word.strip()) > 60:
        return jsonify(error="Enter a filter word or phrase (1–60 characters)."), 400
    word = word.strip()
    try:
        get_db().execute(
            "INSERT INTO dm_word_filters (user_id, channel_id, word) "
            "VALUES (?, ?, ?)",
            (g.user["id"], channel["id"], word.casefold()),
        )
        get_db().commit()
    except sqlite3.IntegrityError:
        return jsonify(error="That word is already filtered in this DM."), 409
    return jsonify(word=word.casefold()), 201


@app.delete("/api/dms/<channel_slug>/filters/<int:filter_id>")
@login_required
def delete_dm_filter(channel_slug, filter_id):
    channel = accessible_channel(
        get_db(), channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None or channel["dm_user1"] is None:
        return jsonify(error="Direct message not found."), 404
    get_db().execute(
        "DELETE FROM dm_word_filters "
        "WHERE id = ? AND user_id = ? AND channel_id = ?",
        (filter_id, g.user["id"], channel["id"]),
    )
    get_db().commit()
    return "", 204


@app.get("/api/word-filters")
@staff_required("Trial Mod")
def list_word_filters():
    rows = get_db().execute(
        "SELECT id, word FROM word_filters ORDER BY word COLLATE NOCASE"
    ).fetchall()
    return jsonify(words=[dict(row) for row in rows])


@app.post("/api/word-filters")
@staff_required("Trial Mod")
def add_word_filter():
    data = request.get_json(silent=True) or {}
    word = data.get("word", "") if isinstance(data, dict) else ""
    if not isinstance(word, str) or not word.strip() or len(word.strip()) > 60:
        return jsonify(error="Enter a filter word or phrase (1–60 characters)."), 400
    word = word.strip()
    try:
        cursor = get_db().execute(
            "INSERT INTO word_filters (word, added_by) VALUES (?, ?)",
            (word.casefold(), g.user["id"]),
        )
        get_db().commit()
    except sqlite3.IntegrityError:
        return jsonify(error="That word is already filtered."), 409
    return jsonify(id=cursor.lastrowid, word=word.casefold()), 201


@app.delete("/api/word-filters/<int:filter_id>")
@staff_required("Trial Mod")
def delete_word_filter(filter_id):
    get_db().execute("DELETE FROM word_filters WHERE id = ?", (filter_id,))
    get_db().commit()
    return "", 204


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
    may_moderate = ROLE_RANK[g.user["role"]] >= ROLE_RANK["Trial Mod"]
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


@app.get("/api/presence")
@login_required
def get_presence():
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="seconds")
    rows = get_db().execute(
        """
        SELECT id, username, role, avatar_filename, custom_tag,
               custom_tag_color, last_seen_at
        FROM users
        WHERE banned_at IS NULL
        ORDER BY
            CASE WHEN last_seen_at IS NOT NULL AND last_seen_at >= ? THEN 0 ELSE 1 END,
            username COLLATE NOCASE
        """,
        (cutoff,),
    ).fetchall()
    users = []
    for row in rows:
        item = dict(row)
        item["role_rank"] = ROLE_RANK[row["role"]]
        item["online"] = bool(
            row["last_seen_at"] is not None and row["last_seen_at"] >= cutoff
        )
        users.append(item)
    users.sort(
        key=lambda item: (
            not item["online"],
            -item["role_rank"],
            item["username"].casefold(),
        )
    )
    return jsonify(users=users)


@app.get("/api/owner/actions")
@staff_required("Owner")
def owner_actions():
    rows = get_db().execute(
        """
        SELECT moderation_actions.id, moderation_actions.action,
               moderation_actions.details, moderation_actions.created_at,
               staff.username AS staff_name, target.username AS target_name
        FROM moderation_actions
        JOIN users staff ON staff.id = moderation_actions.staff_id
        JOIN users target ON target.id = moderation_actions.target_id
        WHERE moderation_actions.staff_id IN (
            SELECT id FROM users WHERE role IN ('Admin', 'Moderator', 'Trial Mod')
        )
        ORDER BY moderation_actions.id DESC LIMIT 200
        """,
    ).fetchall()
    return jsonify(actions=[dict(row) for row in rows])


@app.post("/api/reports")
@login_required
def create_report():
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:500]
    target_id = data.get("target_id")
    message_id = data.get("message_id")
    if not reason:
        return jsonify(error="A report reason is required."), 400
    if not isinstance(target_id, int) and not isinstance(message_id, int):
        return jsonify(error="Choose a user or message to report."), 400
    get_db().execute(
        "INSERT INTO reports (reporter_id, target_id, message_id, reason) "
        "VALUES (?, ?, ?, ?)",
        (
            g.user["id"],
            target_id if isinstance(target_id, int) else None,
            message_id if isinstance(message_id, int) else None,
            reason,
        ),
    )
    get_db().commit()
    return jsonify(result="Report submitted."), 201


@app.get("/api/owner/reports")
@staff_required("Owner")
def owner_reports():
    rows = get_db().execute(
        """
        SELECT reports.id, reports.reason, reports.status, reports.created_at,
               reporter.username AS reporter_name,
               target.username AS target_name, reports.message_id
        FROM reports
        JOIN users reporter ON reporter.id = reports.reporter_id
        LEFT JOIN users target ON target.id = reports.target_id
        ORDER BY reports.id DESC LIMIT 200
        """,
    ).fetchall()
    return jsonify(reports=[dict(row) for row in rows])


@app.post("/api/owner/reports/<int:report_id>/resolve")
@staff_required("Owner")
def resolve_report(report_id):
    get_db().execute(
        "UPDATE reports SET status='resolved' WHERE id=?", (report_id,)
    )
    get_db().commit()
    return jsonify(result="Report resolved.")


@app.get("/api/emojis")
@login_required
def list_emojis():
    rows = get_db().execute(
        "SELECT name, filename FROM custom_emojis ORDER BY name COLLATE NOCASE"
    ).fetchall()
    emojis = {
        row["name"]: url_for("uploaded_file", filename=row["filename"])
        for row in rows
    }
    return jsonify(emojis=emojis)


@app.post("/api/emojis")
@staff_required("Owner")
def create_emoji():
    name = str(request.form.get("name", "")).strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{2,24}", name):
        return jsonify(error="Emoji names must be 2–24 letters, numbers, or underscores."), 400
    upload = request.files.get("emoji")
    if upload is None:
        return jsonify(error="Choose an emoji image file."), 400
    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size > 1024 * 1024:
        return jsonify(error="Emoji images must be 1 MB or smaller."), 400
    try:
        with Image.open(upload.stream) as image:
            image.verify()
        upload.stream.seek(0)
        with Image.open(upload.stream) as image:
            if image.width > 2048 or image.height > 2048:
                return jsonify(error="Emoji images must be 2048 pixels or smaller on each side."), 400
            image_format = image.format
            if image_format not in Image.registered_extensions().values():
                return jsonify(error="This image format is not supported."), 400
            stored_name = f"emoji-{uuid.uuid4().hex}"
            output = io.BytesIO()
            if image_format in {"GIF", "WEBP", "PNG"}:
                extension = image_format.lower()
                upload.stream.seek(0)
                output.write(upload.stream.read())
            else:
                extension = "png"
                image.convert("RGBA").save(output, format="PNG")
            stored_name = f"{stored_name}.{extension}"
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        return jsonify(error="The selected file is not a supported or readable image."), 400
    with open(os.path.join(app.config["UPLOAD_FOLDER"], stored_name), "wb") as image_file:
        image_file.write(output.getvalue())
    try:
        get_db().execute(
            "INSERT INTO custom_emojis (name, filename, created_by) VALUES (?, ?, ?)",
            (name, stored_name, g.user["id"]),
        )
        get_db().commit()
    except sqlite3.IntegrityError:
        os.remove(os.path.join(app.config["UPLOAD_FOLDER"], stored_name))
        return jsonify(error="That emoji name is already in use."), 409
    return jsonify(name=name, url=url_for("uploaded_file", filename=stored_name)), 201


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


def record_moderation_action(target_id, action, details):
    database = get_db()
    database.execute(
        "INSERT INTO moderation_actions (staff_id, target_id, action, details) "
        "VALUES (?, ?, ?, ?)",
        (g.user["id"], target_id, action, details[:500]),
    )
    general = database.execute(
        "SELECT id FROM channels WHERE slug='general'"
    ).fetchone()
    if general is not None:
        database.execute(
            "INSERT INTO messages (user_id, channel_id, content) "
            "VALUES (?, ?, ?)",
            (g.user["id"], general["id"], f"🛡️ {g.user['username']} {details[:1000]}"),
        )
    database.commit()


def parse_duration(value):
    match = re.fullmatch(r"(\d+)(m|h|d)", (value or "").strip().lower())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    if amount < 1:
        return None
    if unit == "m":
        return timedelta(minutes=amount)
    if unit == "h":
        return timedelta(hours=amount)
    return timedelta(days=amount)


@app.post("/api/commands")
@staff_required("Trial Mod")
def run_staff_command():
    data = request.get_json(silent=True) or {}
    command_line = data.get("command", "").strip() if isinstance(data, dict) else ""
    if not command_line.startswith("/"):
        return jsonify(error="Slash commands must start with /."), 400
    parts = command_line.split(maxsplit=3)
    command = parts[0].lower()
    args = parts[1:]
    actor_rank = ROLE_RANK[g.user["role"]]
    database = get_db()

    if command == "/help":
        allowed = ["help", "warn", "mute", "delete", "purge"]
        if actor_rank >= ROLE_RANK["Moderator"]:
            allowed += ["unmute"]
        if actor_rank >= ROLE_RANK["Admin"]:
            allowed += ["role", "invite", "ban", "unban"]
        if actor_rank >= ROLE_RANK["Owner"]:
            allowed += ["announce"]
        return jsonify(commands=[f"/{item}" for item in allowed])

    if command == "/delete":
        if len(args) != 1 or not args[0].isdigit():
            return jsonify(error="Usage: /delete <message-id>"), 400
        message = database.execute(
            "SELECT messages.id, messages.user_id, users.role "
            "FROM messages JOIN users ON users.id = messages.user_id "
            "WHERE messages.id = ?",
            (int(args[0]),),
        ).fetchone()
        if message is None:
            return jsonify(error="Message not found."), 404
        if ROLE_RANK[message["role"]] >= actor_rank:
            return jsonify(error="You can only delete messages below your role."), 403
        database.execute(
            "UPDATE messages SET content='[message removed]', "
            "deleted_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), deleted_by=? "
            "WHERE id=?",
            (g.user["id"], message["id"]),
        )
        database.commit()
        record_moderation_action(
            message["user_id"], "delete", f"deleted message #{message['id']}"
        )
        return jsonify(result="Message deleted.")

    if command == "/purge":
        if len(args) not in {1, 2}:
            return jsonify(error="Usage: /purge <username> [count]"), 400
        target = database.execute(
            "SELECT id, role FROM users WHERE username=? COLLATE NOCASE",
            (args[0],),
        ).fetchone()
        if target is None:
            return jsonify(error="User not found."), 404
        if ROLE_RANK[target["role"]] >= actor_rank:
            return jsonify(error="You can only purge users below your role."), 403
        count = int(args[1]) if len(args) == 2 and args[1].isdigit() else 100
        count = max(1, min(count, 500))
        database.execute(
            """
            UPDATE messages
            SET content='[message removed]',
                deleted_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                deleted_by=?
            WHERE id IN (
                SELECT id FROM messages
                WHERE user_id=? AND deleted_at IS NULL
                ORDER BY id DESC LIMIT ?
            )
            """,
            (g.user["id"], target["id"], count),
        )
        database.commit()
        record_moderation_action(
            target["id"], "purge", f"purged up to {count} messages from {args[0]}"
        )
        return jsonify(result=f"Purged up to {count} messages.")

    if command in {"/warn", "/mute", "/unmute", "/ban", "/unban"}:
        if len(args) < 1:
            return jsonify(error=f"Usage: {command} <username>"), 400
        target = database.execute(
            "SELECT id, username, role FROM users WHERE username=? COLLATE NOCASE",
            (args[0],),
        ).fetchone()
        if target is None:
            return jsonify(error="User not found."), 404
        if target["role"] == "Owner" or ROLE_RANK[target["role"]] >= actor_rank:
            return jsonify(error="You can only manage users below your role."), 403

        if command == "/warn":
            reason = " ".join(args[1:]) if len(args) > 1 else "No reason provided"
            database.execute(
                "INSERT INTO warnings (user_id, staff_id, reason) VALUES (?, ?, ?)",
                (target["id"], g.user["id"], reason[:500]),
            )
            database.commit()
            record_moderation_action(
                target["id"], "warn", f"warned {target['username']}: {reason}"
            )
            return jsonify(result=f"{target['username']} was warned.")

        if command == "/mute":
            duration = parse_duration(args[1] if len(args) > 1 else "")
            if duration is None:
                return jsonify(error="Usage: /mute <username> <30m|1h|1d>"), 400
            if actor_rank == ROLE_RANK["Trial Mod"] and duration > timedelta(hours=1):
                return jsonify(error="Trial Mods can mute for up to 1 hour."), 403
            if actor_rank == ROLE_RANK["Moderator"] and duration > timedelta(days=1):
                return jsonify(error="Moderators can mute for up to 1 day."), 403
            if actor_rank == ROLE_RANK["Admin"] and duration > timedelta(days=30):
                return jsonify(error="Admins can mute for up to 30 days."), 403
            until = (datetime.now(timezone.utc) + duration).isoformat(timespec="seconds")
            database.execute(
                "UPDATE users SET muted_until=? WHERE id=?", (until, target["id"])
            )
            database.commit()
            record_moderation_action(
                target["id"], "mute", f"muted {target['username']} for {args[1]}"
            )
            return jsonify(result=f"{target['username']} was muted.")

        if command == "/unmute":
            if actor_rank < ROLE_RANK["Moderator"]:
                return jsonify(error="Only Moderators and above can unmute users."), 403
            database.execute(
                "UPDATE users SET muted_until=NULL WHERE id=?", (target["id"],)
            )
            database.commit()
            record_moderation_action(
                target["id"], "unmute", f"unmuted {target['username']}"
            )
            return jsonify(result=f"{target['username']} was unmuted.")

        if command in {"/ban", "/unban"}:
            if actor_rank < ROLE_RANK["Admin"]:
                return jsonify(error="Only Admins and above can ban users."), 403
            banned_at = datetime.now(timezone.utc).isoformat(timespec="seconds") if command == "/ban" else None
            database.execute(
                "UPDATE users SET banned_at=? WHERE id=?", (banned_at, target["id"])
            )
            database.commit()
            record_moderation_action(
                target["id"],
                "ban" if command == "/ban" else "unban",
                f"{'banned' if command == '/ban' else 'unbanned'} {target['username']}",
            )
            return jsonify(result=f"{target['username']} was {'banned' if command == '/ban' else 'unbanned'}.")

    if command == "/role":
        if actor_rank < ROLE_RANK["Admin"]:
            return jsonify(error="Only Admins and above can change roles."), 403
        if len(args) < 2:
            return jsonify(error="Usage: /role <username> <Trial Mod|Moderator|Admin|Member>"), 400
        role = " ".join(args[1:])
        if role not in ROLE_NAMES or role == "Owner" or ROLE_RANK[role] >= actor_rank:
            return jsonify(error="You cannot assign that role."), 403
        target = database.execute(
            "SELECT id, role FROM users WHERE username=? COLLATE NOCASE", (args[0],)
        ).fetchone()
        if target is None:
            return jsonify(error="User not found."), 404
        if target["role"] == "Owner" or ROLE_RANK[target["role"]] >= actor_rank:
            return jsonify(error="You can only manage users below your role."), 403
        database.execute("UPDATE users SET role=? WHERE id=?", (role, target["id"]))
        database.commit()
        record_moderation_action(
            target["id"], "role", f"changed {args[0]} to {role}"
        )
        return jsonify(result=f"{args[0]} is now {role}.")

    if command == "/invite":
        if actor_rank < ROLE_RANK["Admin"]:
            return jsonify(error="Only Admins and above can create invitations."), 403
        code = secrets.token_urlsafe(24)
        database.execute(
            "INSERT INTO invitations (code_hash, created_by) VALUES (?, ?)",
            (hashlib.sha256(code.encode("utf-8")).hexdigest(), g.user["id"]),
        )
        database.commit()
        return jsonify(result=url_for("register", invite=code, _external=True))

    if command == "/announce":
        if actor_rank < ROLE_RANK["Owner"]:
            return jsonify(error="Only the Owner can announce."), 403
        text = " ".join(args).strip()[:1000]
        if not text:
            return jsonify(error="Usage: /announce <message>"), 400
        channel = database.execute(
            "SELECT id FROM channels WHERE slug='general'"
        ).fetchone()
        database.execute(
            "INSERT INTO messages (user_id, channel_id, content) VALUES (?, ?, ?)",
            (g.user["id"], channel["id"], f"📢 {text}"),
        )
        database.commit()
        return jsonify(result="Announcement posted.")

    return jsonify(error="Unknown slash command. Use /help."), 404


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
