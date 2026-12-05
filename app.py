import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import stripe
import threading
import time
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urljoin, urlsplit

import click
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageSequence, UnidentifiedImageError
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
database_path = os.environ.get(
    "THINKBABY_DATABASE",
    os.path.join(app.instance_path, "thinkbaby.sqlite3"),
)
app.config.update(
    DATABASE=database_path,
    MAX_CONTENT_LENGTH=11 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("THINKBABY_HTTPS") == "1",
    SCRAMJET_WISP_URL=os.environ.get(
        "SCRAMJET_WISP_URL", "wss://wisp.terbiumon.top/wisp/"
    ).strip(),
    UPLOAD_FOLDER=os.environ.get(
        "THINKBABY_UPLOAD_FOLDER",
        os.path.join(os.path.dirname(os.path.abspath(database_path)), "uploads"),
    ),
)
app.secret_key = os.environ.get("THINKBABY_SECRET_KEY") or secrets.token_hex(32)
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

stripe.api_key = os.environ.get("STRIPE_SECRET_KEY")
STRIPE_PRICE_ID = os.environ.get("STRIPE_PRICE_ID")

def preserve_legacy_uploads(legacy_folder, upload_folder):
    if (
        os.path.abspath(legacy_folder) == os.path.abspath(upload_folder)
        or not os.path.isdir(legacy_folder)
    ):
        return
    for filename in os.listdir(legacy_folder):
        source = os.path.join(legacy_folder, filename)
        destination = os.path.join(upload_folder, filename)
        if (
            not os.path.islink(source)
            and os.path.isfile(source)
            and not os.path.exists(destination)
        ):
            shutil.copy2(source, destination)


preserve_legacy_uploads(
    os.path.join(app.instance_path, "uploads"),
    app.config["UPLOAD_FOLDER"],
)

REQUEST_TIMEOUT = (5, 15)
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_MESSAGE_LENGTH = 1000
LOGIN_WINDOW_SECONDS = 15 * 60
MAX_LOGIN_ATTEMPTS = 10
GN_MATH_CATALOG_URL = "https://gn-math.net/javascript/app.js?v=20260919d"
GN_MATH_CATALOG_CACHE_SECONDS = 15 * 60
GN_MATH_FRAME_HOSTS = (
    "atarisalon.com",
    "bitent.com",
    "html5.gamemonetize.games",
    "pacman.game",
    "the-pizza-editionfree.github.io",
    "www.bubbleshooter.com",
    "www.rekoroyun.com",
    "www.twoplayergames.org",
    "77pen.github.io",
)
GN_MATH_BLOCKED_HOST_REASONS = {
    "html5.gamemonetize.co": "The source denied direct access during verification.",
    "retrogamesonline.io": "The source is currently unavailable.",
    "tylerpalko.github.io": "The source is currently unavailable.",
    "www.crazygames.com": "The source host restricts iframe embedding.",
    "www.retrogames.cc": "The source could not be verified for direct embedding.",
}
_gn_math_catalog_cache = {"expires_at": 0.0, "games": None}
_gn_math_catalog_lock = threading.Lock()
OWNER_USERNAMES = ("Titus", "TungTung")
ROLE_RANK = {
    "Member": 1,
    "Trial Mod": 2,
    "Moderator": 3,
    "Admin": 4,
    "Owner": 5,
}
ROLE_NAMES = tuple(ROLE_RANK)
STAFF_APPLICATION_ROLES = ("Moderator", "Admin", "Trial Mod")
ROLE_BADGES = {
    "Member": "",
    "Trial Mod": "🕒",
    "Moderator": "🛡️🛡️",
    "Admin": "⭐",
    "Owner": "👑",
}
ROLE_EMBLEMS = {
    "Owner": (
        '<svg class="role-emblem owner" viewBox="0 0 104 30" role="img" '
        'aria-label="Owner" xmlns="http://www.w3.org/2000/svg">'
        '<defs><linearGradient id="owner-gold" x2="0" y2="1">'
        '<stop stop-color="#fef08a"/><stop offset=".52" stop-color="#f59e0b"/>'
        '<stop offset="1" stop-color="#b45309"/></linearGradient>'
        '<linearGradient id="owner-highlight" x2="0" y2="1">'
        '<stop stop-color="#fff7c2"/><stop offset="1" stop-color="#fbbf24"/></linearGradient>'
        '</defs><g filter="drop-shadow(0 0 3px #fbbf2480)">'
        '<path d="M4 23 7 8l7 6 8-11 8 11 7-6 3 15z" fill="url(#owner-gold)" '
        'stroke="#713f12" stroke-width="1.3" stroke-linejoin="round"/>'
        '<path d="M7 23h31v4H7z" fill="url(#owner-highlight)" '
        'stroke="#713f12" stroke-width="1"/>'
        '<circle cx="7" cy="7" r="2.4" fill="#ef4444" stroke="#7f1d1d"/>'
        '<circle cx="22" cy="3" r="2.6" fill="#38bdf8" stroke="#075985"/>'
        '<circle cx="37" cy="7" r="2.4" fill="#ef4444" stroke="#7f1d1d"/>'
        '</g><text x="46" y="19" fill="#fde68a" font-size="9" font-weight="800" '
        'font-family="system-ui,sans-serif" letter-spacing=".8">OWNER</text></svg>'
    ),
    "Admin": (
        '<svg class="role-emblem admin" viewBox="0 0 104 30" role="img" '
        'aria-label="Admin" xmlns="http://www.w3.org/2000/svg">'
        '<defs><linearGradient id="admin-shield" x2="0" y2="1">'
        '<stop stop-color="#ef4444"/><stop offset=".55" stop-color="#991b1b"/>'
        '<stop offset="1" stop-color="#1f2937"/></linearGradient></defs>'
        '<path d="m18 2 14 5v8q-1 9-14 13Q5 24 4 15V7z" '
        'fill="url(#admin-shield)" stroke="#d1d5db" stroke-width="1.4"/>'
        '<path d="m18 6 3 6 7 1-5 5 1 6-6-3-6 3 1-6-5-5 7-1z" '
        'fill="#fecaca" stroke="#7f1d1d" stroke-width="1"/>'
        '<rect x="39" y="6" width="57" height="18" rx="9" fill="#7f1d1d" '
        'stroke="#d1d5db" stroke-width="1"/>'
        '<text x="67.5" y="18.5" text-anchor="middle" fill="#fff" font-size="9" '
        'font-weight="850" font-family="system-ui,sans-serif" letter-spacing="1">ADMIN</text></svg>'
    ),
    "Moderator": (
        '<svg class="role-emblem moderator" viewBox="0 0 114 30" role="img" '
        'aria-label="Moderator" xmlns="http://www.w3.org/2000/svg">'
        '<defs><linearGradient id="mod-shield" x2="0" y2="1">'
        '<stop stop-color="#38bdf8"/><stop offset=".55" stop-color="#8b5cf6"/>'
        '<stop offset="1" stop-color="#312e81"/></linearGradient></defs>'
        '<path d="m16 2 13 5v8q-1 9-13 13Q4 24 3 15V7z" '
        'fill="url(#mod-shield)" stroke="#cffafe" stroke-width="1.5"/>'
        '<path d="m11 20 9-11 3 2-9 12-4 1zM19 8l3-3 3 3-3 3z" '
        'fill="#ecfeff" stroke="#155e75" stroke-width=".8"/>'
        '<text x="36" y="19" fill="#bae6fd" font-size="8.5" font-weight="800" '
        'font-family="system-ui,sans-serif" letter-spacing=".45">MODERATOR</text></svg>'
    ),
}
SOUNDBOARD_SOUNDS = {
    "bass_drop": "Bass Drop",
    "error_wobble": "Error Wobble",
    "tiny_victory": "Tiny Victory",
    "record_skip": "Record Skip",
    "la_peace": "La Peace",
    "gah_dayummm": "Gah Dayummm",
    "golden_freddy_scream": "Golden Freddy Scream",
    "fnaf_2_music_box": "FNAF 2 Music Box",
    "fnaf_3_music_box": "FNAF 3 Music Box",
    "balloon_boy_hello": "Balloon Boy Hello",
    "jumpscare_scream": "Jumpscare Scream",
    "fnaf_1_music_box": "FNAF 1 Music Box",
    "love_me_again": "Love Me Again",
    "fahhhhh": "Fahhhhh",
}
SOUNDBOARD_AUDIO_FILES = {
    "la_peace": "sounds/la-peace.mp3",
    "gah_dayummm": "sounds/gah-dayummm.mp3",
    "golden_freddy_scream": "sounds/fnaf-golden-freddy-scream.mp3",
    "fnaf_2_music_box": "sounds/fnaf-2-music-box.mp3",
    "fnaf_3_music_box": "sounds/fnaf-3-music-box.mp3",
    "balloon_boy_hello": "sounds/fnaf-balloon-boy-hello.mp3",
    "jumpscare_scream": "sounds/fnaf-jumpscare-scream.mp3",
    "fnaf_1_music_box": "sounds/fnaf-1-music-box.mp3",
    "love_me_again": "sounds/john-newman-love-me-again.mp3",
    "fahhhhh": "sounds/fahhhhh.mp3",
}
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,24}$")
EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
DEFAULT_CHANNELS = (
    ("general", "General", "A cozy place to chat."),
    ("updates", "Updates", "Official Thinkbaby community updates."),
    ("ideas", "Ideas", "Share ideas for Thinkbaby."),
)
TRIVIA_BOT_USERNAME = "ThinkBot"
TRIVIA_ROUNDS = (
    (
        "Which planet has the largest volcano in our solar system?",
        ("Earth", "Mars", "Venus", "Jupiter"),
        1,
    ),
    (
        "What is the chemical symbol for gold?",
        ("Ag", "Gd", "Au", "Go"),
        2,
    ),
    (
        "How many sides does a hexagon have?",
        ("Five", "Six", "Seven", "Eight"),
        1,
    ),
    (
        "What is the capital of Japan?",
        ("Kyoto", "Osaka", "Tokyo", "Sapporo"),
        2,
    ),
    (
        "Which is the largest ocean on Earth?",
        ("Atlantic", "Indian", "Arctic", "Pacific"),
        3,
    ),
    (
        "What is the most abundant gas in Earth's atmosphere?",
        ("Oxygen", "Nitrogen", "Carbon dioxide", "Hydrogen"),
        1,
    ),
    (
        "Which mammal is the largest animal on Earth?",
        ("African elephant", "Giraffe", "Blue whale", "Polar bear"),
        2,
    ),
    (
        "Which instrument typically has 88 keys?",
        ("Piano", "Harp", "Accordion", "Organ"),
        0,
    ),
    (
        "In chess, which piece moves in an L shape?",
        ("Bishop", "Knight", "Rook", "Queen"),
        1,
    ),
    (
        "What is the name for water falling from clouds as ice crystals?",
        ("Hail", "Dew", "Snow", "Mist"),
        2,
    ),
    (
        "Which evergreen tree is commonly used as a Christmas tree?",
        ("Maple", "Pine", "Palm", "Birch"),
        1,
    ),
    (
        "What is the largest animal on Earth?",
        ("Blue whale", "Elephant", "Giraffe", "Orca"),
        0,
    ),
    (
        "What do you call a group of fish swimming together?",
        ("A flock", "A school", "A herd", "A pack"),
        1,
    ),
)
TRIVIA_INTERVAL_MINUTES = 15
TRIVIA_ANSWERS = (
    "That’s the spirit!",
    "Good guess, but not quite.",
    "The signs point to yes.",
    "Ask again after a bubble break.",
    "Very likely!",
    "Try again when the tide turns.",
)
DEFAULT_PRIVATE_CHANNELS = (
    ("links", "Links", "Owner-only links and resources.", 1, 0),
    ("rules", "Rules", "Community rules and expectations.", 0, 1),
)
PROFILE_BACKGROUND_STYLES = {
    "aurora", "sunset", "midnight", "forest", "rose", "cosmic"
}
NAME_GRADIENT_COLORS = {
    "aurora": "linear-gradient(90deg,#7dd3fc,#c084fc,#6ee7b7,#7dd3fc)",
    "sunset": "linear-gradient(90deg,#fb7185,#fbbf24,#c084fc,#fb7185)",
    "ocean": "linear-gradient(90deg,#34d399,#22d3ee,#818cf8,#34d399)",
    "berry": "linear-gradient(90deg,#f472b6,#a78bfa,#facc15,#f472b6)",
    "galaxy": "linear-gradient(90deg,#818cf8,#e879f9,#67e8f9,#818cf8)",
    "candy": "linear-gradient(90deg,#fb7185,#f9a8d4,#c4b5fd,#fb7185)",
    "ember": "linear-gradient(90deg,#f97316,#facc15,#ef4444,#f97316)",
    "mint": "linear-gradient(90deg,#34d399,#a7f3d0,#22d3ee,#34d399)",
    "pearl": "linear-gradient(90deg,#f8fafc,#cbd5e1,#e9d5ff,#f8fafc)",
    "prism": "linear-gradient(90deg,#f87171,#facc15,#4ade80,#38bdf8,#c084fc,#f87171)",
    "ruby": "linear-gradient(90deg,#fda4af,#e11d48,#7f1d1d,#fda4af)",
    "sapphire": "linear-gradient(90deg,#93c5fd,#2563eb,#312e81,#93c5fd)",
    "amethyst": "linear-gradient(90deg,#e9d5ff,#a855f7,#6b21a8,#e9d5ff)",
    "citrus": "linear-gradient(90deg,#bef264,#facc15,#fb923c,#bef264)",
    "rose-gold": "linear-gradient(90deg,#fbcfe8,#fda4af,#fcd34d,#fbcfe8)",
    "arctic": "linear-gradient(90deg,#e0f2fe,#67e8f9,#a5b4fc,#e0f2fe)",
    "jade": "linear-gradient(90deg,#86efac,#059669,#064e3b,#86efac)",
    "starlight": "linear-gradient(90deg,#fef3c7,#f5d0fe,#bfdbfe,#fef3c7)",
    "flame": "linear-gradient(90deg,#fbbf24,#f97316,#dc2626,#fbbf24)",
    "cotton-candy": "linear-gradient(90deg,#f9a8d4,#c4b5fd,#93c5fd,#f9a8d4)",
    "electric": "linear-gradient(90deg,#a3e635,#22d3ee,#818cf8,#a3e635)",
    "dragonfruit": "linear-gradient(90deg,#fb7185,#d946ef,#7c3aed,#fb7185)",
    "moonlight": "linear-gradient(90deg,#f1f5f9,#a5b4fc,#64748b,#f1f5f9)",
    "firefly": "linear-gradient(90deg,#bef264,#4ade80,#fef08a,#bef264)",
    "christmas": "linear-gradient(90deg,#f8fafc,#22c55e,#ef4444,#facc15,#f8fafc)",
}
NAME_GRADIENT_STYLES = set(NAME_GRADIENT_COLORS)
PREMIUM_NAME_GRADIENT_STYLES = set(NAME_GRADIENT_COLORS) - {
    "aurora", "sunset", "ocean", "berry", "galaxy", "candy", "ember", "mint",
    "pearl", "christmas"
}
CHRISTMAS_TAG_NAMES = frozenset({
    "Snowflake", "Holly", "Candy Cane", "North Star", "Evergreen", "Cranberry",
    "Tinsel", "Mistletoe", "Yuletide", "Icicle", "Pinecone", "Hollyberry",
    "Giftwrap", "Jingle Bell", "Reindeer",
})
CHAT_BANNER_FLAG_CODES = (
    "US", "CA", "GB", "AU", "NZ", "FR", "DE", "IT", "ES", "JP",
    "KR", "CN", "IN", "BR", "MX",
)


def country_flag_emoji(country_code):
    return "".join(chr(127397 + ord(letter)) for letter in country_code)


CHAT_BANNER_ITEMS = {
    f"flag-{code.lower()}": (
        f"{code} Flag",
        country_flag_emoji(code),
    )
    for code in CHAT_BANNER_FLAG_CODES
}
CHAT_BANNER_CATEGORIES = {
    "spongebob": (
        "sb-bikini-bottom-sunbeams",
        "sb-jellyfish-fields",
        "sb-goo-lagoon-sunset",
        "sb-krusty-krab-warmth",
        "sb-rock-bottom-abyss",
    ),
    "south-park": (
        "sp-quiet-mountain-town",
        "sp-bus-stop-blizzard",
        "sp-starks-pond-night",
        "sp-town-autumn-dusk",
        "sp-cozy-cabin-hearth",
    ),
    "weather": (
        "weather-thunderstorm-lightning",
        "weather-golden-hour-sunshower",
        "weather-heavy-alpine-blizzard",
        "weather-aurora-borealis-night",
        "weather-misty-rainy-neon-city",
    ),
}

CHAT_BANNER_ITEMS = {}
for _code in CHAT_BANNER_FLAG_CODES:
    CHAT_BANNER_ITEMS[f"flag-{_code.lower()}"] = (
        f"{_code} Flag",
        country_flag_emoji(_code),
    )

CHAT_BANNER_ITEMS.update({
    # SpongeBob themes
    "sb-bikini-bottom-sunbeams": ("Bikini Bottom Sunbeams", "🫧"),
    "sb-jellyfish-fields": ("Jellyfish Fields", "🪼"),
    "sb-goo-lagoon-sunset": ("Goo Lagoon Sunset", "🌅"),
    "sb-krusty-krab-warmth": ("Krusty Krab Warmth", "🦀"),
    "sb-rock-bottom-abyss": ("Rock Bottom Abyss", "🌑"),
    # South Park themes
    "sp-quiet-mountain-town": ("Quiet Mountain Town", "🏔️"),
    "sp-bus-stop-blizzard": ("Bus Stop Blizzard", "🚌"),
    "sp-starks-pond-night": ("Stark's Pond Night", "🌙"),
    "sp-town-autumn-dusk": ("Town Autumn Dusk", "🍂"),
    "sp-cozy-cabin-hearth": ("Cozy Cabin Hearth", "🔥"),
    # Realistic Weather themes
    "weather-thunderstorm-lightning": ("Thunderstorm & Lightning", "⛈️"),
    "weather-golden-hour-sunshower": ("Golden Hour Sunshower", "🌦️"),
    "weather-heavy-alpine-blizzard": ("Heavy Alpine Blizzard", "❄️"),
    "weather-aurora-borealis-night": ("Aurora Borealis Night", "🌌"),
    "weather-misty-rainy-neon-city": ("Misty Rainy Neon City", "🌃"),
})

CHAT_BANNER_COSTS = {
    # SpongeBob (premium)
    "sb-bikini-bottom-sunbeams": 2500,
    "sb-jellyfish-fields": 2800,
    "sb-goo-lagoon-sunset": 3000,
    "sb-krusty-krab-warmth": 3200,
    "sb-rock-bottom-abyss": 3500,
    # South Park (premium)
    "sp-quiet-mountain-town": 2500,
    "sp-bus-stop-blizzard": 2800,
    "sp-starks-pond-night": 3000,
    "sp-town-autumn-dusk": 3200,
    "sp-cozy-cabin-hearth": 3500,
    # Realistic Weather (premium)
    "weather-thunderstorm-lightning": 4000,
    "weather-golden-hour-sunshower": 4000,
    "weather-heavy-alpine-blizzard": 4200,
    "weather-aurora-borealis-night": 4500,
    "weather-misty-rainy-neon-city": 4500,
}

CHAT_BANNER_STYLES = frozenset(CHAT_BANNER_ITEMS)
PROFILE_FONT_STYLES = {
    "bubble": '"Comic Sans MS", "Trebuchet MS", sans-serif',
    "classic": 'Georgia, "Times New Roman", serif',
    "modern": 'Arial, Helvetica, sans-serif',
    "rounded": '"Trebuchet MS", Verdana, sans-serif',
    "mono": '"Courier New", Courier, monospace',
    "humanist": "Calibri, Candara, sans-serif",
    "book": '"Palatino Linotype", Palatino, serif',
    "formal": '"Times New Roman", Times, serif',
    "slab": '"Rockwell", "Courier New", serif',
    "narrow": '"Arial Narrow", Arial, sans-serif',
    "geometric": '"Century Gothic", Futura, sans-serif',
    "soft": '"Gill Sans", Calibri, sans-serif',
    "retro": '"Lucida Console", Monaco, monospace',
    "editorial": '"Baskerville Old Face", Baskerville, serif',
    "friendly": '"Segoe UI", Tahoma, sans-serif',
    "playful": '"Comic Sans MS", "Marker Felt", cursive',
    "technical": '"Consolas", "Lucida Console", monospace',
    "elegant": '"Garamond", "Book Antiqua", serif',
    "compact": 'Tahoma, Geneva, sans-serif',
    "bold": '"Franklin Gothic Medium", "Arial Narrow", sans-serif',
    "handwritten": '"Segoe Print", "Comic Sans MS", cursive',
}
RETIRED_TAG_NAMES = ("Cozy", "Stargazer", "Tungtung", "Grey Thinker")
DEFAULT_TAGS = (
    ("He / Him", "Pronouns: he / him.", "#60a5fa", 2000, 0),
    ("She / Her", "Pronouns: she / her.", "#f472b6", 2000, 0),
    ("Tungtung Gold", "A golden Tungtung community tag.", "#facc15", 3000, 0),
    ("Snowflake", "A festive winter glow.", "#f8fafc", 2000, 0),
    ("Holly", "A festive winter glow.", "#22c55e", 2000, 0),
    ("Candy Cane", "A festive winter glow.", "#ef4444", 2000, 0),
    ("North Star", "A festive winter glow.", "#f8fafc", 2000, 0),
    ("Evergreen", "A festive winter glow.", "#22c55e", 2000, 0),
    ("Cranberry", "A festive winter glow.", "#ef4444", 2000, 0),
    ("Tinsel", "A festive winter glow.", "#f8fafc", 2000, 0),
    ("Mistletoe", "A festive winter glow.", "#22c55e", 2000, 0),
    ("Yuletide", "A festive winter glow.", "#ef4444", 2000, 0),
    ("Icicle", "A festive winter glow.", "#f8fafc", 2000, 0),
    ("Pinecone", "A festive winter glow.", "#22c55e", 2000, 0),
    ("Hollyberry", "A festive winter glow.", "#ef4444", 2000, 0),
    ("Giftwrap", "A festive winter glow.", "#f8fafc", 2000, 0),
    ("Jingle Bell", "A festive winter glow.", "#22c55e", 2000, 0),
    ("Reindeer", "A festive winter glow.", "#ef4444", 2000, 0),
)
DEFAULT_COSMETICS = (
    ("Sunset Profile", "A warm gradient for your profile.", 2000, "background", "sunset"),
    ("Aurora Profile", "A cool northern-light profile background.", 3000, "background", "aurora"),
    ("Midnight Profile", "A deep night-sky profile background.", 3000, "background", "midnight"),
    ("Aurora Name", "A flowing aurora gradient for your name.", 2500, "name_gradient", "aurora"),
    ("Sunset Name", "A warm flowing gradient for your name.", 2500, "name_gradient", "sunset"),
    ("Ocean Name", "A flowing ocean gradient for your name.", 3000, "name_gradient", "ocean"),
    ("Forest Profile", "A quiet evergreen forest for your profile.", 3500, "background", "forest"),
    ("Rose Profile", "A soft rose-colored profile background.", 4000, "background", "rose"),
    ("Cosmic Profile", "A vivid deep-space profile background.", 4500, "background", "cosmic"),
    ("Berry Name", "A bright berry and lavender name gradient.", 4000, "name_gradient", "berry"),
    ("Galaxy Name", "A luminous cosmic gradient for your name.", 5000, "name_gradient", "galaxy"),
    ("Candy Name", "A soft, animated candy-colored name.", 3000, "name_gradient", "candy"),
    ("Ember Name", "A warm, animated ember-colored name.", 3000, "name_gradient", "ember"),
    ("Mint Name", "A fresh, animated mint-colored name.", 3000, "name_gradient", "mint"),
    ("Pearl Name", "A luminous, animated pearl-colored name.", 3000, "name_gradient", "pearl"),
    ("Christmas Glow Name", "A glowing, animated Christmas name color.", 1000, "name_gradient", "christmas"),
)
CSS_URL_PATTERN = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
CSS_IMPORT_PATTERN = re.compile(r"(@import\s+)(['\"])(.*?)\2", re.IGNORECASE)
DUMMY_PASSWORD_HASH = generate_password_hash("not-a-real-password")
TRIVIA_BOT_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(32))


class ProxyError(ValueError):
    pass


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"], timeout=30)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA busy_timeout = 30000")
        g.db.execute("PRAGMA journal_mode = WAL")
        g.db.execute("PRAGMA synchronous = NORMAL")
        g.db.execute("PRAGMA cache_size = -64000")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    database = g.pop("db", None)
    if database is not None:
        database.close()


def grant_owner_entitlements(database, owner_id):
    owner = database.execute(
        "SELECT role, is_premium FROM users WHERE id = ?", (owner_id,)
    ).fetchone()
    if owner is None or owner["role"] != "Owner":
        return

    missing_item = database.execute(
        """
        SELECT 1 FROM shop_items
        WHERE NOT EXISTS (
            SELECT 1 FROM user_shop_items
            WHERE user_shop_items.user_id = ?
              AND user_shop_items.item_id = shop_items.id
        )
        LIMIT 1
        """,
        (owner_id,),
    ).fetchone()
    if owner["is_premium"] and missing_item is None:
        return
    database.execute(
        "UPDATE users SET is_premium = 1 WHERE id = ?", (owner_id,)
    )
    database.execute(
        """
        INSERT OR IGNORE INTO user_shop_items (user_id, item_id)
        SELECT ?, id FROM shop_items
        """,
        (owner_id,),
    )


def remove_white_edge_background(image):
    rgba = image.convert("RGBA")
    width, height = rgba.size
    for x in range(width):
        for y in {0, height - 1}:
            red, green, blue, alpha = rgba.getpixel((x, y))
            if alpha and min(red, green, blue) >= 230:
                ImageDraw.floodfill(
                    rgba, (x, y), (red, green, blue, 0), thresh=24
                )
    for y in range(height):
        for x in {0, width - 1}:
            red, green, blue, alpha = rgba.getpixel((x, y))
            if alpha and min(red, green, blue) >= 230:
                ImageDraw.floodfill(
                    rgba, (x, y), (red, green, blue, 0), thresh=24
                )
    return rgba


def encode_custom_emoji(image):
    image_format = image.format
    image_info = image.info.copy()
    frames = []
    total_pixels = 0
    for frame in ImageSequence.Iterator(image):
        processed = remove_white_edge_background(frame)
        total_pixels += processed.width * processed.height
        frames.append(processed)
        if total_pixels > 20_000_000:
            raise ValueError("Emoji animations may contain up to 20 megapixels total.")

    output = io.BytesIO()
    extension = "png"
    save_options = {}
    if image_format == "GIF":
        extension = "gif"
        indexed_frames = []
        for frame in frames:
            indexed = frame.convert("RGB").quantize(colors=255)
            palette = indexed.getpalette() or []
            indexed.putpalette(palette + [0] * (768 - len(palette)))
            transparency = frame.getchannel("A").point(
                lambda alpha: 255 if alpha == 0 else 0
            )
            indexed.paste(255, mask=transparency)
            indexed_frames.append(indexed)
        frames = indexed_frames
        save_options = {
            "transparency": 255,
            "disposal": 2,
            "optimize": False,
        }
    elif image_format == "WEBP":
        extension = "webp"
        save_options = {"lossless": True, "method": 6}
    elif image_format == "PNG":
        save_options = {"optimize": True}

    durations = [
        frame.info.get("duration", image_info.get("duration", 100))
        for frame in ImageSequence.Iterator(image)
    ]
    duration_option = durations if len(durations) > 1 else durations[0]
    frames[0].save(
        output,
        format=image_format if image_format in {"GIF", "WEBP", "PNG"} else "PNG",
        save_all=len(frames) > 1,
        append_images=frames[1:],
        duration=duration_option,
        loop=image_info.get("loop", 0),
        **save_options,
    )
    return output.getvalue(), extension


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
            chat_banner TEXT NOT NULL DEFAULT '',
            custom_tag TEXT NOT NULL DEFAULT '',
            muted_until TEXT,
            banned_at TEXT,
            theme_color TEXT NOT NULL DEFAULT '#c084fc',
            coins INTEGER NOT NULL DEFAULT 0,
            last_coin_reward_at TEXT,
            profile_background TEXT NOT NULL DEFAULT '',
            name_gradient TEXT NOT NULL DEFAULT '',
            profile_font TEXT NOT NULL DEFAULT 'modern',
            profile_song TEXT NOT NULL DEFAULT '',
            join_message TEXT NOT NULL DEFAULT '',
            audio_consent_at TEXT,
            is_premium INTEGER NOT NULL DEFAULT 0,
            is_bot INTEGER NOT NULL DEFAULT 0,
            xp INTEGER NOT NULL DEFAULT 0,
            chess_wins INTEGER NOT NULL DEFAULT 0,
            checkers_wins INTEGER NOT NULL DEFAULT 0,
            chess_elo INTEGER NOT NULL DEFAULT 500,
            checkers_elo INTEGER NOT NULL DEFAULT 500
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
            cost INTEGER NOT NULL DEFAULT 50,
            is_premium INTEGER NOT NULL DEFAULT 0,
            item_type TEXT NOT NULL DEFAULT 'tag',
            style_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS user_shop_items (
            user_id INTEGER NOT NULL REFERENCES users(id),
            item_id INTEGER NOT NULL REFERENCES shop_items(id),
            purchased_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            PRIMARY KEY (user_id, item_id)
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
            is_owner_only INTEGER NOT NULL DEFAULT 0,
            read_only INTEGER NOT NULL DEFAULT 0,
            dm_user1 INTEGER REFERENCES users(id),
            dm_user2 INTEGER REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            channel_id INTEGER REFERENCES channels(id),
            content TEXT NOT NULL,
            badge TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            deleted_at TEXT,
            deleted_by INTEGER REFERENCES users(id),
            reply_to_id INTEGER REFERENCES messages(id)
        );
        CREATE TABLE IF NOT EXISTS channel_reads (
            user_id INTEGER NOT NULL REFERENCES users(id),
            channel_id INTEGER NOT NULL REFERENCES channels(id),
            last_seen_message_id INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, channel_id)
        );
        CREATE TABLE IF NOT EXISTS release_updates (
            version TEXT PRIMARY KEY,
            message_id INTEGER NOT NULL REFERENCES messages(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS trivia_schedule (
            channel_id INTEGER PRIMARY KEY REFERENCES channels(id),
            last_started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS trivia_rounds (
            id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL REFERENCES channels(id),
            created_by INTEGER NOT NULL REFERENCES users(id),
            question TEXT NOT NULL,
            choices_json TEXT NOT NULL,
            answer_index INTEGER NOT NULL CHECK (answer_index BETWEEN 0 AND 3),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'expired')),
            winner_id INTEGER REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS game_challenges (
            id INTEGER PRIMARY KEY,
            challenger_id INTEGER NOT NULL REFERENCES users(id),
            challenged_id INTEGER NOT NULL REFERENCES users(id),
            game TEXT NOT NULL CHECK (game IN ('chess', 'checkers')),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'active', 'declined', 'completed')),
            board_state TEXT,
            turn_user_id INTEGER REFERENCES users(id),
            winner_id INTEGER REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS soundboard_events (
            id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL REFERENCES channels(id),
            user_id INTEGER NOT NULL REFERENCES users(id),
            sound_key TEXT NOT NULL CHECK (sound_key IN
                ('bass_drop', 'error_wobble', 'tiny_victory', 'record_skip',
                 'la_peace', 'gah_dayummm', 'golden_freddy_scream',
                 'fnaf_2_music_box', 'fnaf_3_music_box', 'balloon_boy_hello',
                 'jumpscare_scream', 'fnaf_1_music_box', 'love_me_again', 'fahhhhh')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS blackjack_hands (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            wager INTEGER NOT NULL,
            state TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS coin_tips (
            id INTEGER PRIMARY KEY,
            sender_id INTEGER NOT NULL REFERENCES users(id),
            recipient_id INTEGER NOT NULL REFERENCES users(id),
            amount INTEGER NOT NULL CHECK (amount > 0),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS app_migrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS staff_applications (
            id INTEGER PRIMARY KEY,
            applicant_id INTEGER NOT NULL REFERENCES users(id),
            motivation TEXT NOT NULL,
            requested_role TEXT NOT NULL CHECK
                (requested_role IN ('Moderator', 'Admin', 'Trial Mod')),
            scenario_one TEXT NOT NULL,
            scenario_two TEXT NOT NULL,
            scenario_three TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK
                (status IN ('pending', 'approved', 'declined')),
            assigned_role TEXT CHECK
                (assigned_role IS NULL OR assigned_role IN
                    ('Moderator', 'Admin', 'Trial Mod')),
            trial_days INTEGER,
            submitted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            reviewed_by INTEGER REFERENCES users(id),
            reviewed_at TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS staff_applications_pending_user_idx
            ON staff_applications(applicant_id) WHERE status = 'pending';
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip_address TEXT PRIMARY KEY,
            attempts INTEGER NOT NULL,
            window_started REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ban_appeals (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            ban_issued_at TEXT,
            ban_reason TEXT NOT NULL DEFAULT '',
            appeal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            reviewed_by INTEGER REFERENCES users(id),
            reviewed_at TEXT,
            decision_note TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ban_appeals_pending_user_idx
            ON ban_appeals(user_id) WHERE status = 'pending';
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
        "chat_banner",
        "custom_tag",
        "custom_tag_color",
        "muted_until",
        "banned_at",
        "last_seen_at",
        "theme_color",
        "coins",
        "last_coin_reward_at",
        "profile_background",
        "name_gradient",
        "profile_font",
        "profile_song",
        "join_message",
        "audio_consent_at",
        "is_premium",
        "is_bot",
        "xp",
        "chess_wins",
        "checkers_wins",
        "chess_elo",
        "checkers_elo",
    ):
        if column not in user_columns:
            default = " TEXT"
            if column in {
                "banner_filename", "chat_banner", "custom_tag",
                "profile_background", "name_gradient"
            }:
                default = " TEXT NOT NULL DEFAULT ''"
            if column == "profile_font":
                default = " TEXT NOT NULL DEFAULT 'modern'"
            if column == "profile_song":
                default = " TEXT NOT NULL DEFAULT ''"
            if column == "audio_consent_at":
                default = " TEXT"
            if column == "custom_tag_color":
                default = " TEXT NOT NULL DEFAULT '#a8a8a8'"
            if column == "theme_color":
                default = " TEXT NOT NULL DEFAULT '#c084fc'"
            if column == "coins":
                default = " INTEGER NOT NULL DEFAULT 0"
            if column in {"is_premium", "is_bot"}:
                default = " INTEGER NOT NULL DEFAULT 0"
            if column == "join_message":
                default = " TEXT NOT NULL DEFAULT ''"
            if column in {"xp", "chess_wins", "checkers_wins"}:
                default = " INTEGER NOT NULL DEFAULT 0"
            if column in {"chess_elo", "checkers_elo"}:
                default = " INTEGER NOT NULL DEFAULT 500"
            database.execute(f"ALTER TABLE users ADD COLUMN {column}{default}")

    for column, definition in (
        ("ban_reason", " TEXT NOT NULL DEFAULT ''"),
        ("ban_issued_by", " INTEGER"),
        ("ban_expires_at", " TEXT"),
        ("ban_permanent", " INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in user_columns:
            database.execute(f"ALTER TABLE users ADD COLUMN {column}{definition}")

    shop_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(shop_items)")
    }
    if "tag_color" not in shop_columns:
        database.execute(
            "ALTER TABLE shop_items ADD COLUMN tag_color TEXT NOT NULL DEFAULT '#a8a8a8'"
        )
    if "cost" not in shop_columns:
        database.execute(
            "ALTER TABLE shop_items ADD COLUMN cost INTEGER NOT NULL DEFAULT 50"
        )
    if "item_type" not in shop_columns:
        database.execute(
            "ALTER TABLE shop_items ADD COLUMN item_type TEXT NOT NULL DEFAULT 'tag'"
        )
    if "style_key" not in shop_columns:
        database.execute(
            "ALTER TABLE shop_items ADD COLUMN style_key TEXT NOT NULL DEFAULT ''"
        )
    database.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS shop_item_style_idx "
        "ON shop_items(item_type, style_key) WHERE style_key <> ''"
    )

    message_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(messages)")
    }
    if "channel_id" not in message_columns:
        database.execute(
            "ALTER TABLE messages ADD COLUMN channel_id INTEGER REFERENCES channels(id)"
        )
    if "badge" not in message_columns:
        database.execute(
            "ALTER TABLE messages ADD COLUMN badge TEXT NOT NULL DEFAULT ''"
        )

    channel_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(channels)")
    }
    if "is_staff" not in channel_columns:
        database.execute(
            "ALTER TABLE channels ADD COLUMN is_staff INTEGER NOT NULL DEFAULT 0"
        )
    for column in ("is_owner_only", "read_only"):
        if column not in channel_columns:
            database.execute(
                f"ALTER TABLE channels ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0"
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

    updates_channel_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'introductions_to_updates_v1'"
    ).fetchone()
    if updates_channel_migration is None:
        introductions = database.execute(
            "SELECT id FROM channels WHERE slug = 'introductions'"
        ).fetchone()
        updates = database.execute(
            "SELECT id FROM channels WHERE slug = 'updates'"
        ).fetchone()
        if introductions is not None and updates is None:
            database.execute(
                """
                UPDATE channels
                SET slug = 'updates', name = 'Updates',
                    topic = 'Official Thinkbaby community updates.',
                    read_only = 1, is_staff = 0, is_owner_only = 0
                WHERE id = ?
                """,
                (introductions["id"],),
            )
        elif introductions is not None and updates is not None:
            old_channel_id = introductions["id"]
            updates_channel_id = updates["id"]
            database.execute(
                """
                DELETE FROM dm_word_filters
                WHERE channel_id = ? AND EXISTS (
                    SELECT 1 FROM dm_word_filters AS existing_filter
                    WHERE existing_filter.user_id = dm_word_filters.user_id
                      AND existing_filter.channel_id = ?
                      AND existing_filter.word = dm_word_filters.word
                )
                """,
                (old_channel_id, updates_channel_id),
            )
            for table in (
                "messages", "trivia_rounds", "soundboard_events", "dm_word_filters"
            ):
                database.execute(
                    f"UPDATE {table} SET channel_id = ? WHERE channel_id = ?",
                    (updates_channel_id, old_channel_id),
                )
            database.execute("DELETE FROM channels WHERE id = ?", (old_channel_id,))
        database.execute(
            """
            UPDATE channels
            SET name = 'Updates', topic = 'Official Thinkbaby community updates.',
                read_only = 1, is_staff = 0, is_owner_only = 0
            WHERE slug = 'updates'
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('introductions_to_updates_v1')"
        )

    for slug, name, topic in DEFAULT_CHANNELS:
        database.execute(
            "INSERT OR IGNORE INTO channels (slug, name, topic) VALUES (?, ?, ?)",
            (slug, name, topic),
        )
    database.execute("UPDATE channels SET read_only = 1 WHERE slug = 'updates'")
    database.executemany(
        "INSERT OR IGNORE INTO channels "
        "(slug, name, topic, is_owner_only, read_only) VALUES (?, ?, ?, ?, ?)",
        DEFAULT_PRIVATE_CHANNELS,
    )
    message_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(messages)")
    }
    if "reply_to_id" not in message_columns:
        database.execute(
            "ALTER TABLE messages ADD COLUMN reply_to_id INTEGER REFERENCES messages(id)"
        )
    database.execute(
        "INSERT OR IGNORE INTO channels (slug, name, topic, is_staff) "
        "VALUES ('staff', 'Staff', 'Private staff chat.', 1)"
    )
    database.execute(
        "INSERT OR IGNORE INTO channels (slug, name, topic, is_staff, read_only) "
        "VALUES ('mod-rules', 'Mod Rules', 'Private staff guidelines.', 1, 1)"
    )
    general_id = database.execute(
        "SELECT id FROM channels WHERE slug = 'general'"
    ).fetchone()["id"]
    database.execute(
        "UPDATE messages SET channel_id = ? WHERE channel_id IS NULL", (general_id,)
    )
    banner_price_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'animated_profile_banner_prices_v1'"
    ).fetchone()
    if banner_price_migration is None:
        database.execute(
            """
            UPDATE shop_items SET cost = 1000
            WHERE item_type = 'chat_banner' AND style_key IN (
                'christmas-presents', 'christmas-tree',
                'banner-bikini-bubbles', 'banner-jellyfish-fields',
                'banner-pineapple-gold', 'banner-mountain-town',
                'banner-bus-stop', 'banner-orange-parka',
                'banner-christmas-aurora', 'banner-festive-lights',
                'banner-candy-cane'
            )
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) "
            "VALUES ('animated_profile_banner_prices_v1')"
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
    
    database.commit()
    database.execute("BEGIN IMMEDIATE")
    soundboard_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'mp3_soundboard_sounds_v1'"
    ).fetchone()
    if soundboard_migration is None:
        soundboard_schema = database.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'soundboard_events'"
        ).fetchone()["sql"]
        if "'la_peace'" not in soundboard_schema:
            database.execute(
                "ALTER TABLE soundboard_events RENAME TO soundboard_events_legacy"
            )
            database.execute(
                """
                CREATE TABLE soundboard_events (
                    id INTEGER PRIMARY KEY,
                    channel_id INTEGER NOT NULL REFERENCES channels(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    sound_key TEXT NOT NULL CHECK (sound_key IN
                        ('bass_drop', 'error_wobble', 'tiny_victory', 'record_skip',
                         'la_peace', 'gah_dayummm', 'golden_freddy_scream',
                         'fnaf_2_music_box', 'fnaf_3_music_box', 'balloon_boy_hello',
                         'jumpscare_scream', 'fnaf_1_music_box', 'love_me_again', 'fahhhhh')),
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                )
                """
            )
            database.execute(
                "INSERT INTO soundboard_events (id, channel_id, user_id, sound_key, created_at) "
                "SELECT id, channel_id, user_id, sound_key, created_at "
                "FROM soundboard_events_legacy"
            )
            database.execute("DROP TABLE soundboard_events_legacy")
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('mp3_soundboard_sounds_v1')"
        )
    coin_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'everyone_coin_balance_1000_v1'"
    ).fetchone()
    if coin_migration is None:
        database.execute("UPDATE users SET coins = 1000")
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('everyone_coin_balance_1000_v1')"
        )
    price_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'shop_prices_2000_5000_v1'"
    ).fetchone()
    if price_migration is None:
        database.execute(
            """
            UPDATE shop_items
            SET cost = MIN(
                5000,
                MAX(2000, CASE WHEN item_type = 'tag' THEN cost * 40 ELSE cost * 20 END)
            )
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('shop_prices_2000_5000_v1')"
        )
    stats_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'game_and_xp_stats_backfill_v1'"
    ).fetchone()
    if stats_migration is None:
        database.execute(
            """
            UPDATE users
            SET chess_wins = (
                    SELECT COUNT(*) FROM game_challenges
                    WHERE winner_id = users.id AND game = 'chess'
                      AND status = 'completed'
                ),
                checkers_wins = (
                    SELECT COUNT(*) FROM game_challenges
                    WHERE winner_id = users.id AND game = 'checkers'
                      AND status = 'completed'
                ),
                xp = xp
                    + 10 * (SELECT COUNT(*) FROM messages WHERE user_id = users.id)
                    + 50 * (
                        SELECT COUNT(*) FROM game_challenges
                        WHERE winner_id = users.id AND status = 'completed'
                    )
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) "
            "VALUES ('game_and_xp_stats_backfill_v1')"
        )
    owner_coin_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'configured_owners_coin_balance_10000_v1'"
    ).fetchone()
    if owner_coin_migration is None:
        database.execute(
            "UPDATE users SET coins = 10000 "
            "WHERE username COLLATE NOCASE IN (?, ?)",
            OWNER_USERNAMES,
        )
        database.execute(
            "INSERT INTO app_migrations (name) "
            "VALUES ('configured_owners_coin_balance_10000_v1')"
        )
    coin_reset_v2 = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'everyone_coin_balance_1000_v2'"
    ).fetchone()
    if coin_reset_v2 is None:
        database.execute("UPDATE users SET coins = 1000")
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('everyone_coin_balance_1000_v2')"
        )
    staff_reset_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'initial_staff_role_reset_v1'"
    ).fetchone()
    if staff_reset_migration is None:
        database.execute(
            """
            UPDATE users
            SET role = 'Member', trial_mod_until = NULL
            WHERE role IN ('Admin', 'Moderator', 'Trial Mod')
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) "
            "VALUES ('initial_staff_role_reset_v1')"
        )
    christmas_tag_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'christmas_tag_names_v1'"
    ).fetchone()
    if christmas_tag_migration is None:
        database.execute(
            """
            UPDATE shop_items
            SET name = substr(name, length('Christmas: ') + 1)
            WHERE item_type = 'tag' AND name LIKE 'Christmas: %'
            """
        )
        database.execute(
            """
            UPDATE users
            SET custom_tag = substr(custom_tag, length('Christmas: ') + 1)
            WHERE custom_tag LIKE 'Christmas: %'
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('christmas_tag_names_v1')"
        )
    database.executemany(
        """
        INSERT OR IGNORE INTO shop_items
            (name, description, cost, is_premium, item_type, style_key)
        VALUES (?, ?, ?, 0, ?, ?)
        """,
        DEFAULT_COSMETICS,
    )
    for style_key in PREMIUM_NAME_GRADIENT_STYLES:
        database.execute(
            """
            INSERT OR IGNORE INTO shop_items
                (name, description, cost, is_premium, item_type, style_key)
            VALUES (?, ?, 0, 1, 'name_gradient', ?)
            """,
            (
                f"{style_key.replace('-', ' ').title()} Premium Name",
                "A glowing, animated Premium name color.",
                style_key,
            ),
        )
    for style_key, (name, emoji) in CHAT_BANNER_ITEMS.items():
        cost = CHAT_BANNER_COSTS.get(style_key, 1000)
        database.execute(
            """
            INSERT OR IGNORE INTO shop_items
                (name, emoji, description, cost, is_premium, item_type, style_key)
            VALUES (?, ?, ?, ?, 0, 'chat_banner', ?)
            """,
            (
                name,
                emoji,
                "A banner displayed only on your live profile in chat.",
                cost,
                style_key,
            ),
        )
    for name, description, tag_color, cost, is_premium in DEFAULT_TAGS:
        existing_tag = database.execute(
            "SELECT 1 FROM shop_items WHERE name = ? AND item_type = 'tag' LIMIT 1",
            (name,),
        ).fetchone()
        if existing_tag is None:
            database.execute(
                """
                INSERT INTO shop_items
                    (name, description, tag_color, cost, is_premium, item_type)
                VALUES (?, ?, ?, ?, ?, 'tag')
                """,
                (name, description, tag_color, cost, is_premium),
            )
    retired_tag_migration = database.execute(
        "SELECT 1 FROM app_migrations WHERE name = 'retired_profile_tags_v1'"
    ).fetchone()
    if retired_tag_migration is None:
        database.execute(
            """
            UPDATE users SET custom_tag = '', custom_tag_color = '#a8a8a8'
            WHERE lower(custom_tag) IN ('cozy', 'stargazer', 'tungtung', 'grey thinker')
            """
        )
        database.execute(
            "INSERT INTO app_migrations (name) VALUES ('retired_profile_tags_v1')"
        )
    for owner in database.execute(
        "SELECT id FROM users WHERE role = 'Owner'"
    ).fetchall():
        grant_owner_entitlements(database, owner["id"])
    database.commit()
    database.execute(
        "CREATE INDEX IF NOT EXISTS messages_channel_created_idx "
        "ON messages(channel_id, id)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS soundboard_channel_event_idx "
        "ON soundboard_events(channel_id, id)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS messages_user_id_idx ON messages(user_id)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS game_challenges_winner_idx "
        "ON game_challenges(winner_id, game, status)"
    )
    database.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS trivia_active_channel_idx "
        "ON trivia_rounds(channel_id) WHERE status = 'active'"
    )
    trivia_bot = database.execute(
        "SELECT id FROM users WHERE is_bot = 1 LIMIT 1"
    ).fetchone()
    if trivia_bot is None:
        username = TRIVIA_BOT_USERNAME
        suffix = 1
        while database.execute(
            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone():
            suffix += 1
            username = f"{TRIVIA_BOT_USERNAME}{suffix}"
        database.execute(
            "INSERT INTO users (username, password_hash, role, is_bot) "
            "VALUES (?, ?, 'Member', 1)",
            (username, TRIVIA_BOT_PASSWORD_HASH),
        )
    bot = database.execute(
        "SELECT id, username FROM users WHERE is_bot = 1 ORDER BY id LIMIT 1"
    ).fetchone()
    if bot is not None:
        username = TRIVIA_BOT_USERNAME
        suffix = 1
        while database.execute(
            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE AND id != ?",
            (username, bot["id"]),
        ).fetchone():
            username = f"{TRIVIA_BOT_USERNAME}{suffix}"
            suffix += 1
        if bot["username"] != username:
            database.execute(
                "UPDATE users SET username = ? WHERE id = ?",
                (username, bot["id"]),
            )
        database.execute(
            "UPDATE users SET avatar_filename = 'thinkbot.svg' WHERE id = ?",
            (bot["id"],),
        )
    emoji_migration = database.execute(
        "SELECT 1 FROM app_migrations "
        "WHERE name = 'transparent_custom_emoji_backgrounds'"
    ).fetchone()
    if emoji_migration is None:
        for emoji in database.execute(
            "SELECT filename FROM custom_emojis"
        ).fetchall():
            filename = emoji["filename"]
            if os.path.basename(filename) != filename:
                app.logger.warning("Skipping custom emoji with unsafe filename.")
                continue
            path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            try:
                with Image.open(path) as image:
                    image.load()
                    encoded, _ = encode_custom_emoji(image)
                with open(path, "wb") as image_file:
                    image_file.write(encoded)
            except (FileNotFoundError, UnidentifiedImageError, OSError, ValueError) as error:
                app.logger.warning(
                    "Could not make custom emoji %s transparent: %s", filename, error
                )
        database.execute(
            "INSERT INTO app_migrations (name) "
            "VALUES ('transparent_custom_emoji_backgrounds')"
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


# Simple in-memory rate limiter for API endpoints
_rate_limit_store = {}
_rate_limit_lock = threading.Lock()

def check_rate_limit(identifier, max_requests, window_seconds):
    """Check if a request should be rate limited. Returns True if allowed."""
    now = time.monotonic()
    with _rate_limit_lock:
        # Clean old entries
        cutoff = now - window_seconds
        _rate_limit_store[identifier] = [
            t for t in _rate_limit_store.get(identifier, [])
            if t > cutoff
        ]
        requests = _rate_limit_store.get(identifier, [])
        if len(requests) >= max_requests:
            return False
        requests.append(now)
        _rate_limit_store[identifier] = requests
        return True


@app.before_request
def load_user_and_check_csrf():
    # Rate limit API endpoints
    if request.path.startswith("/api/"):
        ip = request.remote_addr or "unknown"
        endpoint = request.endpoint or "unknown"
        key = f"api:{ip}:{endpoint}"
        # Different limits for different endpoint types
        if any(ep in endpoint for ep in ("message", "trivia", "soundboard", "tip", "shop")):
            if not check_rate_limit(key, max_requests=30, window_seconds=60):
                return jsonify(error="Rate limit exceeded. Please slow down."), 429
        else:
            if not check_rate_limit(key, max_requests=60, window_seconds=60):
                return jsonify(error="Rate limit exceeded. Please slow down."), 429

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
        now = datetime.now(timezone.utc)
        now_text = now.isoformat(timespec="seconds")
        online_cutoff = (now - timedelta(minutes=2)).isoformat(timespec="seconds")
        last_seen = g.user["last_seen_at"]
        became_online = last_seen is None or last_seen < online_cutoff
        last_seen_dt = _parse_dt(last_seen)
        stale = last_seen_dt is None or (now - last_seen_dt) > timedelta(seconds=30)
        if became_online or stale:
            database.execute(
                "UPDATE users SET last_seen_at = ? WHERE id = ?",
                (now_text, g.user["id"]),
            )
            database.commit()
        if g.user["role"] == "Owner":
            grant_owner_entitlements(database, g.user["id"])
        if became_online:
            joiner = database.execute(
                "SELECT id, is_premium, join_message FROM users WHERE id = ?",
                (g.user["id"],),
            ).fetchone()
            join_message = joiner["join_message"].strip()
            if joiner["is_premium"] and join_message:
                filtered = any(
                    contains_filtered_word(join_message, row["word"])
                    for row in database.execute(
                        "SELECT word FROM word_filters"
                    ).fetchall()
                )
                general = database.execute(
                    "SELECT id FROM channels WHERE slug = 'general'"
                ).fetchone()
                if general is not None and not filtered:
                    database.execute(
                        "INSERT INTO messages (user_id, channel_id, content) "
                        "VALUES (?, ?, ?)",
                        (joiner["id"], general["id"], f"👋 {join_message[:160]}"),
                    )
                    database.commit()
        database.commit()
        g.user = database.execute(
            "SELECT * FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()

    if g.user is not None and clear_expired_ban(database, g.user):
        g.user = database.execute(
            "SELECT * FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        expected = session.get("_csrf_token", "")
        if not supplied or not secrets.compare_digest(supplied, expected):
            abort(400, description="The form expired. Reload the page and try again.")


@app.context_processor
def add_template_helpers():
    return {
        "csrf_token": csrf_token,
        "role_badges": ROLE_BADGES,
        "role_emblems": ROLE_EMBLEMS,
    }


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")

    # Cache static assets aggressively
    if request.endpoint == "static":
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif request.endpoint in {"index", "shop", "profile", "settings", "games", "leaderboard"}:
        response.headers["Cache-Control"] = "private, max-age=60"
    elif request.endpoint and request.endpoint.startswith("api/"):
        response.headers["Cache-Control"] = "private, max-age=0, must-revalidate"

    connect_sources = "'self'"
    frame_sources = "'self'"
    script_sources = "'self' 'unsafe-inline'"
    if request.endpoint == "web_browser" and app.config["SCRAMJET_WISP_URL"]:
        try:
            _, wisp_origin = parse_wisp_endpoint(app.config["SCRAMJET_WISP_URL"])
        except ValueError:
            pass
        else:
            connect_sources += f" data: {wisp_origin}"
            script_sources += " 'wasm-unsafe-eval'"
    if request.endpoint == "browser_games":
        frame_sources += " " + " ".join(
            f"https://{host}" for host in GN_MATH_FRAME_HOSTS
        )
    if request.endpoint in {"index", "shop"}:
        script_sources += " https://code.iconify.design"
        connect_sources += " https://api.iconify.design"
    response.headers.setdefault(
        "Content-Security-Policy",
        f"default-src 'self'; script-src {script_sources}; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        f"connect-src {connect_sources}; frame-src {frame_sources}; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'self'",
    )
    return response


def ban_is_active(user):
    if user is None or user["banned_at"] is None:
        return False
    # Owners can never be banned by ordinary moderation (and /ban refuses to
    # target them). Ignore any stale/legacy ban record on an owner account.
    if user["role"] == "Owner":
        return False
    if user["ban_permanent"]:
        return True
    expires_at = user["ban_expires_at"]
    if not expires_at:
        return True
    try:
        return datetime.fromisoformat(expires_at) > datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return True


def clear_expired_ban(database, user):
    if user is None or user["banned_at"] is None:
        return False
    if user["role"] == "Owner":
        database.execute(
            "UPDATE users SET banned_at = NULL, ban_reason = '', ban_issued_by = NULL, "
            "ban_expires_at = NULL, ban_permanent = 0 WHERE id = ?",
            (user["id"],),
        )
        database.commit()
        app.logger.info("Cleared stale ban record on owner id %s", user["id"])
        return True
    if user["ban_permanent"] or not user["ban_expires_at"]:
        return False
    try:
        expired = datetime.fromisoformat(user["ban_expires_at"]) <= datetime.now(
            timezone.utc
        )
    except (ValueError, TypeError):
        return False
    if not expired:
        return False
    database.execute(
        "UPDATE users SET banned_at = NULL, ban_reason = '', ban_issued_by = NULL, "
        "ban_expires_at = NULL, ban_permanent = 0 WHERE id = ?",
        (user["id"],),
    )
    database.commit()
    app.logger.info("Ban expired for user id %s", user["id"])
    return True


def _parse_dt(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in first."), 401
            return redirect(url_for("login"))
        if ban_is_active(g.user):
            allowed = {"banned", "submit_appeal", "logout", "uploaded_file", "health"}
            if request.endpoint in allowed or (
                request.endpoint is not None and request.endpoint.startswith("static")
            ):
                return view(*args, **kwargs)
            if request.path.startswith("/api/"):
                return (
                    jsonify(error="Your account is suspended.", code="banned"),
                    403,
                )
            return redirect(url_for("banned"))
        return view(*args, **kwargs)

    return wrapped


def parse_wisp_endpoint(value):
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("SCRAMJET_WISP_URL must be a valid WSS URL.") from exc

    if (
        parsed.scheme != "wss"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
        or not parsed.path.startswith("/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "SCRAMJET_WISP_URL must use WSS on the standard port without credentials, "
            "query parameters, or a fragment."
        )

    return value, f"wss://{parsed.netloc}"


def _validated_gn_math_source(source):
    if not isinstance(source, str) or not source or len(source) > 2048:
        return None, "GN-Math does not provide a direct game URL."
    try:
        parsed = urlsplit(source)
        port = parsed.port
    except ValueError:
        return None, "This source URL is invalid."
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
        or not parsed.path.startswith("/")
        or parsed.fragment
    ):
        return None, "This source URL is not eligible for direct embedding."

    host = parsed.hostname.lower()
    if host in GN_MATH_BLOCKED_HOST_REASONS:
        return None, GN_MATH_BLOCKED_HOST_REASONS[host]
    if host not in GN_MATH_FRAME_HOSTS:
        return None, "This source has not been verified for direct embedding."
    return source, ""


def _normalize_gn_math_catalog(source):
    if not isinstance(source, str) or len(source.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ValueError("The GN-Math catalog response is invalid.")
    marker = re.search(r"\bconst\s+GAME_DATA\s*=\s*", source)
    if marker is None:
        raise ValueError("The GN-Math catalog format is invalid.")

    payload = source[marker.end():].lstrip()
    try:
        entries, _ = json.JSONDecoder().raw_decode(payload)
    except json.JSONDecodeError as exc:
        raise ValueError("The GN-Math catalog format is invalid.") from exc
    if not isinstance(entries, list) or len(entries) > 5000:
        raise ValueError("The GN-Math catalog has an invalid entry list.")

    games = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = entry.get("name")
        category = entry.get("categoryName") or entry.get("category")
        if not isinstance(title, str) or not title.strip():
            continue
        if not isinstance(category, str) or not category.strip():
            category = "Other"
        game_url, unavailable_reason = _validated_gn_math_source(entry.get("src"))
        games.append(
            {
                "title": title.strip()[:160],
                "category": category.strip()[:80],
                "src": game_url,
                "embeddable": game_url is not None,
                "unavailable_reason": unavailable_reason,
            }
        )
    return games


def get_gn_math_catalog():
    with _gn_math_catalog_lock:
        now = time.monotonic()
        if (
            _gn_math_catalog_cache["games"] is not None
            and now < _gn_math_catalog_cache["expires_at"]
        ):
            return _gn_math_catalog_cache["games"]

        response = requests.get(
            GN_MATH_CATALOG_URL,
            headers={"Accept": "application/javascript"},
            timeout=(5, 15),
            allow_redirects=False,
            stream=True,
        )
        try:
            response.raise_for_status()
            if response.is_redirect:
                raise requests.RequestException(
                    "The GN-Math catalog endpoint returned a redirect."
                )
            chunks = []
            total_bytes = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > MAX_RESPONSE_BYTES:
                    raise ValueError("The GN-Math catalog response is too large.")
                chunks.append(chunk)
            source = b"".join(chunks).decode("utf-8-sig", errors="replace")
        finally:
            response.close()

        games = _normalize_gn_math_catalog(source)
        _gn_math_catalog_cache["games"] = games
        _gn_math_catalog_cache["expires_at"] = (
            time.monotonic() + GN_MATH_CATALOG_CACHE_SECONDS
        )
        return games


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


def titus_owner_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if g.user["role"] != "Owner" or g.user["username"].casefold() != "titus":
            abort(403)
        return view(*args, **kwargs)

    return wrapped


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
    is_bot = bool(row["is_bot"]) if "is_bot" in row.keys() else False
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "is_bot": is_bot,
        "badge": row["badge"] if "badge" in row.keys() else "",
        "role_badge": ROLE_BADGES[row["role"]],
        "is_premium": bool(row["is_premium"]) if "is_premium" in row.keys() else False,
        "name_gradient": (
            row["name_gradient"]
            if "name_gradient" in row.keys()
            and row["name_gradient"] in NAME_GRADIENT_STYLES
            else ""
        ),
        "custom_tag": row["custom_tag"] if "custom_tag" in row.keys() else "",
        "custom_tag_color": (
            row["custom_tag_color"] if "custom_tag_color" in row.keys() else "#a8a8a8"
        ),
        "profile_url": url_for("member_profile", username=row["username"]),
        "avatar_url": (
            url_for(
                "static",
                filename="thinkbot.svg" if is_bot else "thinkbaby.png",
            )
            if is_bot or row["avatar_filename"] == "thinkbaby.png"
            else (
                url_for("uploaded_file", filename=row["avatar_filename"])
                if row["avatar_filename"]
                else None
            )
        ),
        "content": row["content"],
        "mentions": [],
        "mentioned_current_user": False,
        "created_at": row["created_at"],
        "deleted": row["deleted_at"] is not None,
        "reply_to": (
            {
                "id": row["reply_to_id"],
                "username": row["reply_to_username"],
                "content": (
                    "[Message removed]"
                    if row["reply_to_deleted_at"] is not None
                    else row["reply_to_content"]
                ),
            }
            if row["reply_to_id"] is not None
            else None
        ),
        "can_delete": (
            (
                row["user_id"] == viewer_id
                or ROLE_RANK[viewer_role] >= ROLE_RANK["Trial Mod"]
            )
            and (
                not row["channel_read_only"]
                and not row["channel_owner_only"]
                or viewer_role == "Owner"
            )
        ),
    }


def build_mention_pattern(usernames):
    if not usernames:
        return None
    alternatives = "|".join(
        re.escape(username)
        for username in sorted(usernames, key=len, reverse=True)
    )
    return re.compile(rf"(?<![\w@])@({alternatives})(?!\w)", re.IGNORECASE)


def active_mention_usernames(database):
    return [
        row["username"]
        for row in database.execute(
            "SELECT username FROM users WHERE banned_at IS NULL AND is_bot = 0 "
            "ORDER BY username COLLATE NOCASE"
        ).fetchall()
    ]


def annotate_message_mentions(message, pattern, current_username, usernames):
    if pattern is None or message["deleted"]:
        return
    canonical_names = {username.casefold(): username for username in usernames}
    message["mentions"] = list(dict.fromkeys(
        canonical_names[match.group(1).casefold()]
        for match in pattern.finditer(message["content"])
    ))
    message["mentioned_current_user"] = any(
        username.casefold() == current_username.casefold()
        for username in message["mentions"]
    )


def level_for_xp(total_xp):
    level = 1
    remaining_xp = total_xp
    while remaining_xp >= level * 100:
        remaining_xp -= level * 100
        level += 1
    return level


def award_game_win(database, game, winner_id, loser_id):
    rating_column, wins_column = {
        "chess": ("chess_elo", "chess_wins"),
        "checkers": ("checkers_elo", "checkers_wins"),
    }[game]
    ratings = {
        row["id"]: row[rating_column]
        for row in database.execute(
            f"SELECT id, {rating_column} FROM users WHERE id IN (?, ?)",
            (winner_id, loser_id),
        ).fetchall()
    }
    winner_rating = ratings[winner_id]
    loser_rating = ratings[loser_id]
    expected_score = 1 / (1 + 10 ** ((loser_rating - winner_rating) / 400))
    rating_change = max(1, round(32 * (1 - expected_score)))
    database.execute(
        f"UPDATE users SET {wins_column} = {wins_column} + 1, "
        f"{rating_column} = {rating_column} + ?, xp = xp + 50 WHERE id = ?",
        (rating_change, winner_id),
    )
    database.execute(
        f"UPDATE users SET {rating_column} = MAX(0, {rating_column} - ?) "
        "WHERE id = ?",
        (rating_change, loser_id),
    )


def accessible_channel(database, channel_slug, user_id, role):
    channel = database.execute(
        "SELECT id, slug, name, topic, is_staff, is_owner_only, read_only, "
        "dm_user1, dm_user2 "
        "FROM channels WHERE slug = ?",
        (channel_slug,),
    ).fetchone()
    if channel is None:
        return None
    if channel["is_staff"] and ROLE_RANK[role] < ROLE_RANK["Trial Mod"]:
        return None
    if channel["is_owner_only"] and role != "Owner":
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
        SELECT id, slug, name, topic, is_staff, is_owner_only, read_only,
               dm_user1, dm_user2
        FROM channels
        WHERE (is_owner_only = 0 AND is_staff = 0
               AND dm_user1 IS NULL AND dm_user2 IS NULL)
           OR (is_owner_only = 1 AND ? = 'Owner')
           OR (is_staff = 1 AND ? >= ?)
           OR dm_user1 = ? OR dm_user2 = ?
        ORDER BY id
        """,
        (
            g.user["role"],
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
    if channel["slug"] == "mod-rules":
        owner = database.execute(
            "SELECT id FROM users WHERE role = 'Owner' ORDER BY id LIMIT 1"
        ).fetchone()
        if owner is not None:
            moderator_rules = (
                "Moderator guidelines: use your permissions only to keep the community safe and usable.",
                "Be impartial. Do not moderate personal disagreements, retaliate, or use staff tools to benefit yourself or friends.",
                "Use the least severe effective action: explain the issue, warn, then timeout or restrict when appropriate. Escalate serious safety issues promptly.",
                "Apply the public community rules consistently. Remove harmful content and document the reason for significant actions.",
                "Protect privacy. Never share private reports, personal information, or internal staff discussions outside the moderation team.",
                "Keep evidence and reports confidential. Do not promise outcomes, encourage pile-ons, or discuss active cases in public.",
                "When uncertain, pause and ask another moderator or the Owner. The Owner can review any moderation decision.",
            )
            database.execute("BEGIN IMMEDIATE")
            seed = database.execute(
                "INSERT OR IGNORE INTO app_migrations (name) "
                "VALUES ('mod_rules_guidelines_v1')"
            )
            if seed.rowcount == 1:
                database.executemany(
                    "INSERT INTO messages (user_id, channel_id, content) "
                    "VALUES (?, ?, ?)",
                    ((owner["id"], channel["id"], rule) for rule in moderator_rules),
                )
            database.commit()
    text_channels = [item for item in channels if item["dm_user1"] is None]
    dm_channels = [item for item in channels if item["dm_user1"] is not None]
    members = database.execute(
        "SELECT id, username FROM users "
        "WHERE id != ? AND banned_at IS NULL AND is_bot = 0 "
        "ORDER BY username COLLATE NOCASE",
        (g.user["id"],),
    ).fetchall()
    mention_usernames = active_mention_usernames(database)
    pending_application_count = 0
    if g.user["role"] == "Owner" and g.user["username"].casefold() == "titus":
        pending_application_count = database.execute(
            "SELECT COUNT(*) FROM staff_applications WHERE status = 'pending'"
        ).fetchone()[0]
    return render_template(
        "index.html",
        user=g.user,
        name_gradient=(
            g.user["name_gradient"]
            if g.user["name_gradient"] in NAME_GRADIENT_STYLES
            else ""
        ),
        role_rank=ROLE_RANK[g.user["role"]],
        role_ranks=ROLE_RANK,
        role_names=ROLE_NAMES,
        role_badges=ROLE_BADGES,
        name_gradient_styles=sorted(NAME_GRADIENT_STYLES),
        name_gradient_colors=NAME_GRADIENT_COLORS,
        christmas_tag_names=CHRISTMAS_TAG_NAMES,
        chat_banner_emojis={
            key: value[1] for key, value in CHAT_BANNER_ITEMS.items()
        },
        chat_banner_styles=sorted(CHAT_BANNER_STYLES),
        chat_banner_categories=CHAT_BANNER_CATEGORIES,
        audio_consent_stored=bool(g.user["audio_consent_at"]),
        channels=text_channels,
        dm_channels=dm_channels,
        members=members,
        mention_usernames=mention_usernames,
        soundboard_sounds=SOUNDBOARD_SOUNDS,
        soundboard_audio_files={
            key: url_for("static", filename=filename)
            for key, filename in SOUNDBOARD_AUDIO_FILES.items()
        },
        channel=channel,
        channel_name=channel_name,
        can_send_messages=not channel["read_only"] or g.user["role"] == "Owner",
        coins=g.user["coins"],
        pending_application_count=pending_application_count,
    )


@app.get("/health")
def health():
    """Health check endpoint for load balancers and monitoring."""
    try:
        database = get_db()
        database.execute("SELECT 1").fetchone()
        return jsonify(status="ok", database="connected"), 200
    except Exception as exc:
        return jsonify(status="error", database=str(exc)), 503


@app.get("/uploads/<path:filename>")
@login_required
def uploaded_file(filename):
    safe_name = secure_filename(filename)
    if not safe_name or not os.path.isfile(
        os.path.join(app.config["UPLOAD_FOLDER"], safe_name)
    ):
        return redirect(url_for("static", filename="thinkbaby.png"))
    response = send_from_directory(
        app.config["UPLOAD_FOLDER"], safe_name, conditional=True
    )
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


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
    try:
        with Image.open(upload.stream) as probe:
            probe.verify()
    except (UnidentifiedImageError, OSError, ValueError):
        return "invalid"
    upload.stream.seek(0)
    stored_name = f"{prefix}-{uuid.uuid4().hex}.{extension}"
    upload.save(os.path.join(app.config["UPLOAD_FOLDER"], stored_name))
    return stored_name


@app.get("/shop")
@login_required
def shop():
    database = get_db()
    rows = database.execute(
        """
        SELECT shop_items.id, shop_items.name, shop_items.emoji,
               shop_items.description, shop_items.tag_color, shop_items.cost,
               shop_items.is_premium, shop_items.item_type, shop_items.style_key,
               EXISTS (
                   SELECT 1 FROM user_shop_items
                   WHERE user_shop_items.user_id = ?
                     AND user_shop_items.item_id = shop_items.id
               ) AS is_owned
        FROM shop_items
        WHERE NOT (shop_items.item_type = 'tag' AND lower(shop_items.name)
                   IN ('cozy', 'stargazer', 'tungtung', 'grey thinker'))
        ORDER BY shop_items.item_type, shop_items.is_premium,
                                shop_items.id
        """,
        (g.user["id"],),
    ).fetchall()
    items = []
    equipped = {
        "tag": g.user["custom_tag"],
        "background": g.user["profile_background"],
        "name_gradient": g.user["name_gradient"],
        "chat_banner": g.user["chat_banner"],
    }
    for row in rows:
        item = dict(row)
        if (
            item["item_type"] == "chat_banner"
            and item["style_key"].startswith("flag-")
            and item["style_key"] not in CHAT_BANNER_ITEMS
        ):
            continue
        item["is_equipped"] = item["item_type"] in equipped and (
            item["name"] == equipped["tag"]
            if item["item_type"] == "tag"
            else item["style_key"] == equipped[item["item_type"]]
        )
        items.append(item)
    return render_template(
        "shop.html",
        user=g.user,
        items=items,
        coins=g.user["coins"],
        role_rank=ROLE_RANK[g.user["role"]],
        role_badges=ROLE_BADGES,
        profile_background_styles=PROFILE_BACKGROUND_STYLES,
        name_gradient_styles=NAME_GRADIENT_STYLES,
        name_gradient_colors=NAME_GRADIENT_COLORS,
        christmas_tag_names=CHRISTMAS_TAG_NAMES,
        chat_banner_emojis={
            key: value[1] for key, value in CHAT_BANNER_ITEMS.items()
        },
        chat_banner_styles=sorted(CHAT_BANNER_STYLES),
        chat_banner_categories=CHAT_BANNER_CATEGORIES,
    )


@app.get("/casino")
@login_required
def casino():
    return render_template("casino.html", user=g.user, coins=g.user["coins"])


@app.get("/browser-games/sw.js")
def browser_games_service_worker():
    response = send_from_directory(
        app.static_folder,
        "browser-games-sw.js",
        mimetype="application/javascript",
    )
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/browser-games/"
    return response


@app.get("/browser-games/")
@login_required
def browser_games():
    return render_template("game_library.html", user=g.user)


@app.get("/game-library/catalog.json")
@login_required
def game_library_catalog():
    try:
        games = get_gn_math_catalog()
    except (requests.RequestException, ValueError) as exc:
        app.logger.error("Could not load the GN-Math catalog: %s", exc)
        return jsonify(error="The GN-Math catalog is temporarily unavailable."), 502
    response = jsonify(games)
    response.headers["Cache-Control"] = "private, max-age=900"
    return response


@app.get("/moderation-rules/")
def moderation_rules():
    return render_template("moderation_rules.html")


@app.get("/staff-applications/")
@login_required
def staff_applications():
    database = get_db()
    application = database.execute(
        """
        SELECT status, requested_role, assigned_role, trial_days, submitted_at
        FROM staff_applications
        WHERE applicant_id = ?
        ORDER BY id DESC LIMIT 1
        """,
        (g.user["id"],),
    ).fetchone()
    is_reviewer = (
        g.user["role"] == "Owner"
        and g.user["username"].casefold() == "titus"
    )
    applications = []
    if is_reviewer:
        applications = database.execute(
            """
            SELECT staff_applications.*, users.username
            FROM staff_applications
            JOIN users ON users.id = staff_applications.applicant_id
            WHERE staff_applications.status = 'pending'
            ORDER BY staff_applications.submitted_at, staff_applications.id
            """
        ).fetchall()
    can_apply = (
        g.user["role"] == "Member"
        and not g.user["is_bot"]
        and (application is None or application["status"] == "declined")
    )
    return render_template(
        "staff_applications.html",
        user=g.user,
        application=application,
        applications=applications,
        is_reviewer=is_reviewer,
        can_apply=can_apply,
    )


@app.post("/staff-applications/")
@login_required
def submit_staff_application():
    if g.user["role"] != "Member" or g.user["is_bot"]:
        flash("Only community members can submit a staff application.", "error")
        return redirect(url_for("staff_applications"))

    motivation = request.form.get("motivation", "").strip()
    requested_role = request.form.get("requested_role", "")
    scenario_one = request.form.get("scenario_one", "").strip()
    scenario_two = request.form.get("scenario_two", "").strip()
    scenario_three = request.form.get("scenario_three", "").strip()
    answers = (motivation, scenario_one, scenario_two, scenario_three)
    if requested_role not in STAFF_APPLICATION_ROLES:
        flash("Choose a valid staff role to apply for.", "error")
        return redirect(url_for("staff_applications"))
    if any(len(answer) < 15 or len(answer) > 1200 for answer in answers):
        flash("Answer every question using 15–1,200 characters.", "error")
        return redirect(url_for("staff_applications"))

    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    pending = database.execute(
        """
        SELECT 1 FROM staff_applications
        WHERE applicant_id = ? AND status = 'pending'
        """,
        (g.user["id"],),
    ).fetchone()
    if pending is not None:
        database.rollback()
        flash("You already have an application waiting for review.", "error")
        return redirect(url_for("staff_applications"))
    database.execute(
        """
        INSERT INTO staff_applications
            (applicant_id, motivation, requested_role,
             scenario_one, scenario_two, scenario_three)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            g.user["id"],
            motivation,
            requested_role,
            scenario_one,
            scenario_two,
            scenario_three,
        ),
    )
    database.commit()
    flash("Your application was sent to Titus for review.", "success")
    return redirect(url_for("staff_applications"))


@app.post("/staff-applications/<int:application_id>/review")
@titus_owner_required
def review_staff_application(application_id):
    database = get_db()
    decision = request.form.get("decision")
    database.execute("BEGIN IMMEDIATE")
    application = database.execute(
        """
        SELECT staff_applications.id, staff_applications.applicant_id,
               staff_applications.status, users.role AS applicant_role,
               users.banned_at
        FROM staff_applications
        JOIN users ON users.id = staff_applications.applicant_id
        WHERE staff_applications.id = ?
        """,
        (application_id,),
    ).fetchone()
    if application is None or application["status"] != "pending":
        database.rollback()
        flash("That application is no longer waiting for review.", "error")
        return redirect(url_for("staff_applications"))

    reviewed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if decision == "decline":
        database.execute(
            """
            UPDATE staff_applications
            SET status = 'declined', reviewed_by = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (g.user["id"], reviewed_at, application_id),
        )
        database.commit()
        flash("The application was declined.", "success")
        return redirect(url_for("staff_applications"))

    assigned_role = request.form.get("role", "")
    if decision != "approve" or assigned_role not in STAFF_APPLICATION_ROLES:
        database.rollback()
        flash("Choose whether to approve or decline with a valid role.", "error")
        return redirect(url_for("staff_applications"))
    if application["applicant_role"] != "Member" or application["banned_at"] is not None:
        database.rollback()
        flash("Only an active member can be promoted from an application.", "error")
        return redirect(url_for("staff_applications"))

    trial_days = None
    trial_mod_until = None
    if assigned_role == "Trial Mod":
        try:
            trial_days = int(request.form.get("trial_days", ""))
        except ValueError:
            trial_days = 0
        if not 1 <= trial_days <= 7:
            database.rollback()
            flash("Temporary moderator terms must be between 1 and 7 days.", "error")
            return redirect(url_for("staff_applications"))
        trial_mod_until = (
            datetime.now(timezone.utc) + timedelta(days=trial_days)
        ).isoformat(timespec="seconds")

    database.execute(
        "UPDATE users SET role = ?, trial_mod_until = ? WHERE id = ?",
        (assigned_role, trial_mod_until, application["applicant_id"]),
    )
    database.execute(
        """
        UPDATE staff_applications
        SET status = 'approved', assigned_role = ?, trial_days = ?,
            reviewed_by = ?, reviewed_at = ?
        WHERE id = ?
        """,
        (assigned_role, trial_days, g.user["id"], reviewed_at, application_id),
    )
    database.commit()
    flash(f"Application approved; {assigned_role} role assigned.", "success")
    return redirect(url_for("staff_applications"))


@app.get("/web-browser/")
@login_required
def web_browser():
    wisp_url = app.config["SCRAMJET_WISP_URL"]
    wisp_origin = ""
    if wisp_url:
        try:
            wisp_url, wisp_origin = parse_wisp_endpoint(wisp_url)
        except ValueError as exc:
            app.logger.error("Invalid SCRAMJET_WISP_URL configuration: %s", exc)
            abort(503, description="The approved Wisp endpoint is not configured correctly.")
    return render_template(
        "web_browser.html",
        user=g.user,
        wisp_url=wisp_url,
        wisp_origin=wisp_origin,
    )


@app.get("/games")
@login_required
def games():
    members = get_db().execute(
        "SELECT id, username FROM users "
        "WHERE id != ? AND banned_at IS NULL AND is_bot = 0 "
        "ORDER BY username COLLATE NOCASE",
        (g.user["id"],),
    ).fetchall()
    return render_template(
        "games.html", user=g.user, members=members, coins=g.user["coins"]
    )


@app.get("/leaderboard")
@login_required
def leaderboard():
    rows = get_db().execute(
        """
        SELECT users.id, users.username, users.chess_wins, users.chess_elo,
               users.checkers_wins, users.checkers_elo, users.xp,
               COUNT(messages.id) AS messages_sent
        FROM users
        LEFT JOIN messages ON messages.user_id = users.id
        WHERE users.banned_at IS NULL AND users.is_bot = 0
        GROUP BY users.id
        ORDER BY (users.chess_wins + users.checkers_wins) DESC,
                 (users.chess_elo + users.checkers_elo) DESC,
                 users.xp DESC, messages_sent DESC, users.username COLLATE NOCASE
        """
    ).fetchall()
    entries = []
    for row in rows:
        entry = dict(row)
        entry["level"] = level_for_xp(entry["xp"])
        entries.append(entry)
    return render_template(
        "leaderboard.html",
        leaderboard=entries,
        user=g.user,
        coins=g.user["coins"],
    )


@app.post("/api/shop/select")
@login_required
def select_shop_tag():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a valid shop item."), 400
    item_id = data.get("item_id")
    if not isinstance(item_id, int) or isinstance(item_id, bool):
        return jsonify(error="Choose a valid shop item."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    item = database.execute(
        "SELECT name, tag_color, cost, is_premium, item_type, style_key "
        "FROM shop_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if item is None:
        database.rollback()
        return jsonify(error="Shop item not found."), 404
    if item["item_type"] == "tag" and item["name"].casefold() in {
        name.casefold() for name in RETIRED_TAG_NAMES
    }:
        database.rollback()
        return jsonify(error="That tag is no longer available."), 404
    if item["is_premium"] and not g.user["is_premium"]:
        database.rollback()
        return jsonify(error="This cosmetic requires Premium."), 403
    valid_style = (
        item["item_type"] == "tag"
        or (
            item["item_type"] == "background"
            and item["style_key"] in PROFILE_BACKGROUND_STYLES
        )
        or (
            item["item_type"] == "name_gradient"
            and item["style_key"] in NAME_GRADIENT_STYLES
        )
        or (
            item["item_type"] == "chat_banner"
            and item["style_key"] in CHAT_BANNER_STYLES
        )
    )
    if not valid_style:
        database.rollback()
        return jsonify(error="This cosmetic is not configured correctly."), 409
    owned = database.execute(
        "SELECT 1 FROM user_shop_items WHERE user_id = ? AND item_id = ?",
        (g.user["id"], item_id),
    ).fetchone()
    if owned is None:
        if g.user["role"] != "Owner":
            purchase = database.execute(
                "UPDATE users SET coins = coins - ? WHERE id = ? AND coins >= ?",
                (item["cost"], g.user["id"], item["cost"]),
            )
            if purchase.rowcount != 1:
                database.rollback()
                return jsonify(error="You do not have enough coins for this cosmetic."), 409
        database.execute(
            "INSERT INTO user_shop_items (user_id, item_id) VALUES (?, ?)",
            (g.user["id"], item_id),
        )
    tag = item["name"]
    if item["item_type"] == "tag":
        database.execute(
            "UPDATE users SET custom_tag=?, custom_tag_color=? WHERE id=?",
            (tag, item["tag_color"], g.user["id"]),
        )
    elif item["item_type"] == "background":
        database.execute(
            "UPDATE users SET profile_background=? WHERE id=?",
            (item["style_key"], g.user["id"]),
        )
    elif item["item_type"] == "name_gradient":
        database.execute(
            "UPDATE users SET name_gradient=? WHERE id=?",
            (item["style_key"], g.user["id"]),
        )
    else:
        database.execute(
            "UPDATE users SET chat_banner=? WHERE id=?",
            (item["style_key"], g.user["id"]),
        )
    coins = database.execute(
        "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()["coins"]
    database.commit()
    return jsonify(
        tag=tag,
        name=tag,
        item_type=item["item_type"],
        style_key=item["style_key"],
        coins=coins,
        purchased=owned is None,
    )


@app.post("/api/shop/unequip")
@login_required
def unequip_shop_item():
    data = request.get_json(silent=True) or {}
    item_type = data.get("item_type") if isinstance(data, dict) else None
    updates = {
        "tag": "custom_tag = '', custom_tag_color = '#a8a8a8'",
        "background": "profile_background = ''",
        "name_gradient": "name_gradient = ''",
        "chat_banner": "chat_banner = ''",
    }
    if not isinstance(item_type, str) or item_type not in updates:
        return jsonify(error="Choose a valid cosmetic to remove."), 400
    get_db().execute(
        f"UPDATE users SET {updates[item_type]} WHERE id = ?",
        (g.user["id"],),
    )
    get_db().commit()
    return jsonify(result="Cosmetic removed.")


@app.post("/api/shop/items")
@staff_required("Owner")
def create_shop_item():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="A tag name and cost are required."), 400
    name = str(data.get("name", "")).strip()[:30]
    description = str(data.get("description", "")).strip()[:160]
    tag_color = str(data.get("tag_color", "#a8a8a8")).strip()
    cost = data.get("cost", 0)
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", tag_color):
        tag_color = "#a8a8a8"
    is_premium = 1 if data.get("is_premium") is True else 0
    if not name:
        return jsonify(error="A tag name is required."), 400
    if not isinstance(cost, int) or isinstance(cost, bool) or not 2000 <= cost <= 5000:
        return jsonify(error="Tag cost must be between 2,000 and 5,000 coins."), 400
    cursor = get_db().execute(
        "INSERT INTO shop_items (name, emoji, description, tag_color, cost, is_premium) "
        "VALUES (?, '', ?, ?, ?, ?)",
        (name, description, tag_color, cost, is_premium),
    )
    get_db().commit()
    return jsonify(id=cursor.lastrowid, name=name), 201


@app.patch("/api/shop/items/<int:item_id>")
@staff_required("Owner")
def update_shop_item(item_id):
    data = request.get_json(silent=True) or {}
    tag_color = data.get("tag_color") if isinstance(data, dict) else None
    if not isinstance(tag_color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", tag_color):
        return jsonify(error="Choose a valid tag color."), 400
    database = get_db()
    item = database.execute(
        "SELECT name FROM shop_items WHERE id = ? AND item_type = 'tag'",
        (item_id,),
    ).fetchone()
    if item is None:
        return jsonify(error="Tag not found."), 404
    database.execute(
        "UPDATE shop_items SET tag_color = ? WHERE id = ?", (tag_color, item_id)
    )
    database.execute(
        "UPDATE users SET custom_tag_color = ? WHERE custom_tag = ? COLLATE NOCASE",
        (tag_color, item["name"]),
    )
    database.commit()
    return jsonify(id=item_id, tag_color=tag_color)


def _game_board(game):
    board = [[None for _ in range(8)] for _ in range(8)]
    if game == "chess":
        back_row = ["R", "N", "B", "Q", "K", "B", "N", "R"]
        board[0] = ["b" + piece for piece in back_row]
        board[1] = ["bP"] * 8
        board[6] = ["wP"] * 8
        board[7] = ["w" + piece for piece in back_row]
    else:
        for row in range(3):
            for col in range(8):
                if (row + col) % 2:
                    board[row][col] = "b"
        for row in range(5, 8):
            for col in range(8):
                if (row + col) % 2:
                    board[row][col] = "w"
    return {"board": board, "turn": "white"}


def _clear_chess_path(board, source_row, source_col, target_row, target_col):
    row_step = (target_row > source_row) - (target_row < source_row)
    col_step = (target_col > source_col) - (target_col < source_col)
    row = source_row + row_step
    col = source_col + col_step
    while (row, col) != (target_row, target_col):
        if board[row][col] is not None:
            return False
        row += row_step
        col += col_step
    return True


def _move_basic_piece(state, source, target):
    source_row, source_col = source
    target_row, target_col = target
    board = state["board"]
    piece = board[source_row][source_col]
    destination = board[target_row][target_col]
    if piece is None or source == target:
        return "Choose a piece and a different destination."
    side = "white" if piece[0] == "w" else "black"
    if side != state["turn"]:
        return "It is not your turn."
    if destination is not None and destination[0] == piece[0]:
        return "You cannot capture your own piece."

    row_delta = target_row - source_row
    col_delta = target_col - source_col
    row_distance = abs(row_delta)
    col_distance = abs(col_delta)
    if state["game"] == "chess":
        kind = piece[1]
        forward = -1 if side == "white" else 1
        if kind == "P":
            valid = (
                col_delta == 0
                and destination is None
                and (
                    row_delta == forward
                    or (
                        row_delta == 2 * forward
                        and source_row == (6 if side == "white" else 1)
                        and board[source_row + forward][source_col] is None
                    )
                )
            ) or (
                row_delta == forward
                and col_distance == 1
                and destination is not None
            )
            if not valid:
                return "That pawn move is not allowed."
        elif kind == "N":
            if sorted((row_distance, col_distance)) != [1, 2]:
                return "That knight move is not allowed."
        elif kind in {"B", "R", "Q"}:
            diagonal = row_distance == col_distance and row_distance > 0
            straight = (row_delta == 0) != (col_delta == 0)
            valid = (
                diagonal if kind == "B" else
                straight if kind == "R" else
                diagonal or straight
            )
            if not valid or not _clear_chess_path(
                board, source_row, source_col, target_row, target_col
            ):
                return "That piece cannot move there."
        elif kind == "K":
            if max(row_distance, col_distance) != 1:
                return "That king move is not allowed."
        else:
            return "Unknown chess piece."
        captured_king = destination == ("bK" if side == "white" else "wK")
        board[target_row][target_col] = piece
        board[source_row][source_col] = None
        if kind == "P" and target_row in {0, 7}:
            board[target_row][target_col] = piece[0] + "Q"
        return side if captured_king else None

    directions = (-1, 1) if piece.isupper() else ((-1,) if side == "white" else (1,))
    if row_distance == 1 and col_distance == 1 and row_delta in directions:
        if destination is not None:
            return "A checkers piece must jump to capture."
    elif row_distance == 2 and col_distance == 2:
        if not piece.isupper() and row_delta not in {direction * 2 for direction in directions}:
            return "That checkers piece cannot capture backward."
        middle = board[(source_row + target_row) // 2][(source_col + target_col) // 2]
        if destination is not None or middle is None or middle[0].lower() == piece.lower():
            return "That checkers capture is not allowed."
        board[(source_row + target_row) // 2][(source_col + target_col) // 2] = None
    else:
        return "That checkers move is not allowed."
    board[target_row][target_col] = piece
    board[source_row][source_col] = None
    if (piece == "w" and target_row == 0) or (piece == "b" and target_row == 7):
        board[target_row][target_col] = piece.upper()
    opponent = "b" if side == "white" else "w"
    if not any(item and item.lower() == opponent for line in board for item in line):
        return side
    return None


def _blackjack_value(cards):
    ranks = [card[:-1] for card in cards]
    total = sum(
        11 if rank == "A" else
        10 if rank in {"J", "Q", "K"} else
        int(rank)
        for rank in ranks
    )
    aces = ranks.count("A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def _public_blackjack_state(hand, reveal_dealer=False):
    state = json.loads(hand["state"])
    return {
        "id": hand["id"],
        "wager": hand["wager"],
        "status": hand["status"],
        "player": state["player"],
        "player_total": _blackjack_value(state["player"]),
        "dealer": state["dealer"] if reveal_dealer else state["dealer"][:1],
        "dealer_total": _blackjack_value(state["dealer"]) if reveal_dealer else None,
        "dealer_hidden": not reveal_dealer and hand["status"] == "active",
        "result": state.get("result", ""),
    }


def _finish_blackjack(database, hand, state, payout, result):
    state["result"] = result
    database.execute(
        "UPDATE blackjack_hands SET state = ?, status = 'completed' WHERE id = ?",
        (json.dumps(state), hand["id"]),
    )
    if payout:
        database.execute(
            "UPDATE users SET coins = coins + ? WHERE id = ?",
            (payout, hand["user_id"]),
        )


def _get_challenge(database, challenge_id):
    return database.execute(
        """
        SELECT game_challenges.*, challenger.username AS challenger_name,
               challenged.username AS challenged_name,
               turn_user.username AS turn_name, winner.username AS winner_name
        FROM game_challenges
        JOIN users AS challenger ON challenger.id = game_challenges.challenger_id
        JOIN users AS challenged ON challenged.id = game_challenges.challenged_id
        LEFT JOIN users AS turn_user ON turn_user.id = game_challenges.turn_user_id
        LEFT JOIN users AS winner ON winner.id = game_challenges.winner_id
        WHERE game_challenges.id = ?
        """,
        (challenge_id,),
    ).fetchone()


def _challenge_payload(challenge):
    payload = dict(challenge)
    payload["board_state"] = (
        json.loads(challenge["board_state"]) if challenge["board_state"] else None
    )
    return payload


@app.get("/api/wallet")
@login_required
def wallet():
    return jsonify(coins=g.user["coins"])


@app.post("/api/tips")
@login_required
def send_tip():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a member and a tip amount."), 400
    recipient_id = data.get("recipient_id")
    amount = data.get("amount")
    if (
        not isinstance(recipient_id, int)
        or isinstance(recipient_id, bool)
        or not isinstance(amount, int)
        or isinstance(amount, bool)
        or not 1 <= amount <= 100000
    ):
        return jsonify(error="Tips must be a whole number from 1 to 100,000 coins."), 400
    if recipient_id == g.user["id"]:
        return jsonify(error="You cannot tip yourself."), 400

    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    recipient = database.execute(
        "SELECT id, username FROM users "
        "WHERE id = ? AND banned_at IS NULL AND is_bot = 0",
        (recipient_id,),
    ).fetchone()
    if recipient is None:
        database.rollback()
        return jsonify(error="That member is unavailable for tips."), 404
    debit = database.execute(
        "UPDATE users SET coins = coins - ? "
        "WHERE id = ? AND coins >= ? AND banned_at IS NULL",
        (amount, g.user["id"], amount),
    )
    if debit.rowcount != 1:
        database.rollback()
        return jsonify(error="You do not have enough coins for that tip."), 409
    database.execute(
        "UPDATE users SET coins = coins + ? WHERE id = ?",
        (amount, recipient_id),
    )
    database.execute(
        "INSERT INTO coin_tips (sender_id, recipient_id, amount) VALUES (?, ?, ?)",
        (g.user["id"], recipient_id, amount),
    )
    database.commit()
    balance = database.execute(
        "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()["coins"]
    return jsonify(coins=balance, recipient=recipient["username"], amount=amount), 201


@app.post("/api/casino/play")
@login_required
def play_casino_game():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a casino game and wager."), 400
    game = data.get("game")
    wager = data.get("wager")
    if not isinstance(game, str) or game not in {"slots", "coinflip"}:
        return jsonify(error="Choose slots or coin flip."), 400
    if not isinstance(wager, int) or isinstance(wager, bool) or not 1 <= wager <= 1000:
        return jsonify(error="Wagers must be between 1 and 1,000 coins."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    debit = database.execute(
        "UPDATE users SET coins = coins - ? WHERE id = ? AND coins >= ?",
        (wager, g.user["id"], wager),
    )
    if debit.rowcount != 1:
        database.rollback()
        return jsonify(error="You do not have enough coins for that wager."), 409

    if game == "coinflip":
        choice = data.get("choice")
        if not isinstance(choice, str) or choice not in {"heads", "tails"}:
            database.rollback()
            return jsonify(error="Choose heads or tails."), 400
        outcome = secrets.choice(("heads", "tails"))
        payout = wager + (wager * 4) // 5 if choice == outcome else 0
        result = {"game": game, "choice": choice, "outcome": outcome, "payout": payout}
    else:
        symbols = ("🍒", "🍋", "🔔", "⭐")
        reels = [secrets.choice(symbols) for _ in range(3)]
        payout = wager * 4 if len(set(reels)) == 1 else wager if len(set(reels)) == 2 else 0
        result = {"game": game, "reels": reels, "payout": payout}
    if payout:
        database.execute(
            "UPDATE users SET coins = coins + ? WHERE id = ?",
            (payout, g.user["id"]),
        )
    database.commit()
    result["coins"] = database.execute(
        "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()["coins"]
    return jsonify(result=result)


@app.post("/api/casino/blackjack")
@login_required
def start_blackjack():
    data = request.get_json(silent=True) or {}
    wager = data.get("wager") if isinstance(data, dict) else None
    if not isinstance(wager, int) or isinstance(wager, bool) or not 1 <= wager <= 1000:
        return jsonify(error="Wagers must be between 1 and 1,000 coins."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    active = database.execute(
        "SELECT id FROM blackjack_hands WHERE user_id = ? AND status = 'active'",
        (g.user["id"],),
    ).fetchone()
    if active is not None:
        database.rollback()
        return jsonify(error="Finish your active blackjack hand first."), 409
    debit = database.execute(
        "UPDATE users SET coins = coins - ? WHERE id = ? AND coins >= ?",
        (wager, g.user["id"], wager),
    )
    if debit.rowcount != 1:
        database.rollback()
        return jsonify(error="You do not have enough coins for that wager."), 409
    deck = [
        rank + suit
        for rank in ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")
        for suit in "CDHS"
    ]
    secrets.SystemRandom().shuffle(deck)
    state = {
        "deck": deck,
        "player": [deck.pop(), deck.pop()],
        "dealer": [deck.pop(), deck.pop()],
        "result": "",
    }
    player_total = _blackjack_value(state["player"])
    dealer_total = _blackjack_value(state["dealer"])
    status = "active"
    if player_total == 21:
        status = "completed"
        if dealer_total == 21:
            payout, result = wager, "Push — your wager was returned."
        else:
            payout = wager * 2
            result = "Blackjack!"
        state["result"] = result
        if payout:
            database.execute(
                "UPDATE users SET coins = coins + ? WHERE id = ?",
                (payout, g.user["id"]),
            )
    cursor = database.execute(
        "INSERT INTO blackjack_hands (user_id, wager, state, status) "
        "VALUES (?, ?, ?, ?)",
        (g.user["id"], wager, json.dumps(state), status),
    )
    database.commit()
    hand = database.execute(
        "SELECT * FROM blackjack_hands WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    return jsonify(
        hand=_public_blackjack_state(hand, reveal_dealer=status == "completed"),
        coins=database.execute(
            "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()["coins"],
    ), 201


@app.get("/api/casino/blackjack/active")
@login_required
def active_blackjack_hand():
    hand = get_db().execute(
        "SELECT * FROM blackjack_hands "
        "WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
        (g.user["id"],),
    ).fetchone()
    return jsonify(
        hand=_public_blackjack_state(hand) if hand is not None else None
    )


@app.post("/api/casino/blackjack/<int:hand_id>")
@login_required
def play_blackjack_hand(hand_id):
    data = request.get_json(silent=True) or {}
    action = data.get("action") if isinstance(data, dict) else None
    if action not in {"hit", "stand"}:
        return jsonify(error="Choose hit or stand."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    hand = database.execute(
        "SELECT * FROM blackjack_hands WHERE id = ? AND user_id = ?",
        (hand_id, g.user["id"]),
    ).fetchone()
    if hand is None:
        database.rollback()
        return jsonify(error="Blackjack hand not found."), 404
    if hand["status"] != "active":
        database.rollback()
        return jsonify(error="That blackjack hand is already finished."), 409
    state = json.loads(hand["state"])
    payout = 0
    if action == "hit":
        state["player"].append(state["deck"].pop())
        if _blackjack_value(state["player"]) > 21:
            _finish_blackjack(database, hand, state, 0, "Bust — you lose this hand.")
    else:
        while _blackjack_value(state["dealer"]) < 17:
            state["dealer"].append(state["deck"].pop())
        player_total = _blackjack_value(state["player"])
        dealer_total = _blackjack_value(state["dealer"])
        if dealer_total > 21 or player_total > dealer_total:
            payout = hand["wager"] * 2
            result = "You win!"
        elif player_total == dealer_total:
            payout = hand["wager"]
            result = "Push — your wager was returned."
        else:
            result = "Dealer wins this hand."
        _finish_blackjack(database, hand, state, payout, result)
    if action == "hit" and _blackjack_value(state["player"]) <= 21:
        database.execute(
            "UPDATE blackjack_hands SET state = ? WHERE id = ?",
            (json.dumps(state), hand_id),
        )
    database.commit()
    hand = database.execute(
        "SELECT * FROM blackjack_hands WHERE id = ?", (hand_id,)
    ).fetchone()
    return jsonify(
        hand=_public_blackjack_state(hand, reveal_dealer=hand["status"] == "completed"),
        coins=database.execute(
            "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()["coins"],
    )


@app.get("/api/games/challenges")
@login_required
def game_challenges():
    rows = get_db().execute(
        """
        SELECT game_challenges.*, challenger.username AS challenger_name,
               challenged.username AS challenged_name,
               turn_user.username AS turn_name, winner.username AS winner_name
        FROM game_challenges
        JOIN users AS challenger ON challenger.id = game_challenges.challenger_id
        JOIN users AS challenged ON challenged.id = game_challenges.challenged_id
        LEFT JOIN users AS turn_user ON turn_user.id = game_challenges.turn_user_id
        LEFT JOIN users AS winner ON winner.id = game_challenges.winner_id
        WHERE challenger_id = ? OR challenged_id = ?
        ORDER BY game_challenges.id DESC LIMIT 50
        """,
        (g.user["id"], g.user["id"]),
    ).fetchall()
    return jsonify(challenges=[_challenge_payload(row) for row in rows])


@app.post("/api/games/challenges")
@login_required
def create_game_challenge():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a member and game to challenge."), 400
    target_id = data.get("user_id")
    game = data.get("game")
    if not isinstance(game, str) or game not in {"chess", "checkers"}:
        return jsonify(error="Choose chess or checkers."), 400
    if not isinstance(target_id, int) or isinstance(target_id, bool):
        return jsonify(error="Choose a member to challenge."), 400
    if target_id == g.user["id"]:
        return jsonify(error="You cannot challenge yourself."), 400
    target = get_db().execute(
        "SELECT id FROM users "
        "WHERE id = ? AND banned_at IS NULL AND is_bot = 0",
        (target_id,),
    ).fetchone()
    if target is None:
        return jsonify(error="Member not found."), 404
    cursor = get_db().execute(
        "INSERT INTO game_challenges (challenger_id, challenged_id, game) "
        "VALUES (?, ?, ?)",
        (g.user["id"], target_id, game),
    )
    get_db().commit()
    challenge = _get_challenge(get_db(), cursor.lastrowid)
    return jsonify(challenge=_challenge_payload(challenge)), 201


@app.post("/api/games/challenges/<int:challenge_id>/respond")
@login_required
def respond_to_game_challenge(challenge_id):
    data = request.get_json(silent=True) or {}
    accept = data.get("accept") if isinstance(data, dict) else None
    if not isinstance(accept, bool):
        return jsonify(error="Choose whether to accept the challenge."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    challenge = database.execute(
        "SELECT * FROM game_challenges WHERE id = ?",
        (challenge_id,),
    ).fetchone()
    if challenge is None or challenge["challenged_id"] != g.user["id"]:
        database.rollback()
        return jsonify(error="Challenge not found."), 404
    if challenge["status"] != "pending":
        database.rollback()
        return jsonify(error="That challenge is no longer pending."), 409
    if accept:
        state = _game_board(challenge["game"])
        state["game"] = challenge["game"]
        state["white_id"] = challenge["challenger_id"]
        state["black_id"] = challenge["challenged_id"]
        database.execute(
            "UPDATE game_challenges SET status = 'active', board_state = ?, "
            "turn_user_id = challenger_id, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
            "WHERE id = ?",
            (json.dumps(state), challenge_id),
        )
    else:
        database.execute(
            "UPDATE game_challenges SET status = 'declined', "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
            (challenge_id,),
        )
    database.commit()
    return jsonify(challenge=_challenge_payload(_get_challenge(database, challenge_id)))


@app.post("/api/games/challenges/<int:challenge_id>/move")
@login_required
def make_game_move(challenge_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a valid move."), 400
    coordinates = [
        data.get("from_row"),
        data.get("from_col"),
        data.get("to_row"),
        data.get("to_col"),
    ]
    if any(
        not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 8
        for value in coordinates
    ):
        return jsonify(error="Move coordinates must be between 0 and 7."), 400
    database = get_db()
    database.execute("BEGIN IMMEDIATE")
    challenge = database.execute(
        "SELECT * FROM game_challenges WHERE id = ?",
        (challenge_id,),
    ).fetchone()
    if challenge is None or g.user["id"] not in {
        challenge["challenger_id"], challenge["challenged_id"]
    }:
        database.rollback()
        return jsonify(error="Game not found."), 404
    if challenge["status"] != "active":
        database.rollback()
        return jsonify(error="That game is no longer active."), 409
    if challenge["turn_user_id"] != g.user["id"]:
        database.rollback()
        return jsonify(error="It is not your turn."), 403
    state = json.loads(challenge["board_state"])
    state["game"] = challenge["game"]
    winner_side = _move_basic_piece(
        state, coordinates[:2], coordinates[2:]
    )
    if winner_side and winner_side not in {"white", "black"}:
        database.rollback()
        return jsonify(error=winner_side), 400
    winner_id = (
        state["white_id"] if winner_side == "white" else
        state["black_id"] if winner_side == "black" else None
    )
    turn_user_id = challenge["turn_user_id"]
    if winner_id is None:
        state["turn"] = "black" if state["turn"] == "white" else "white"
        turn_user_id = (
            state["white_id"] if state["turn"] == "white" else state["black_id"]
        )
    database.execute(
        """
        UPDATE game_challenges
        SET board_state = ?, turn_user_id = ?, winner_id = ?,
            status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE id = ?
        """,
        (
            json.dumps(state),
            turn_user_id,
            winner_id,
            "completed" if winner_id is not None else "active",
            challenge_id,
        ),
    )
    if winner_id is not None:
        loser_id = (
            challenge["challenged_id"]
            if winner_id == challenge["challenger_id"]
            else challenge["challenger_id"]
        )
        award_game_win(database, challenge["game"], winner_id, loser_id)
    database.commit()
    return jsonify(challenge=_challenge_payload(_get_challenge(database, challenge_id)))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        bio = request.form.get("bio", "").strip()
        profile_font = request.form.get("profile_font", "modern")
        join_message = request.form.get("join_message", "").strip()
        profile_song = request.form.get("profile_song", "").strip()
        if len(bio) > 280:
            flash("Your bio must be 280 characters or fewer.", "error")
        elif profile_font not in PROFILE_FONT_STYLES:
            flash("Choose one of the available profile fonts.", "error")
        elif g.user["is_premium"] and len(join_message) > 160:
            flash("Join messages must be 160 characters or fewer.", "error")
        elif g.user["is_premium"] and len(profile_song) > 500:
            flash("Profile song links must be 500 characters or fewer.", "error")
        elif g.user["is_premium"] and profile_song and (
            not is_http_url(profile_song) or urlsplit(profile_song).scheme != "https"
        ):
            flash("Profile songs must use a valid HTTPS link.", "error")
        elif g.user["is_premium"] and any(
            contains_filtered_word(join_message, row["word"])
            for row in get_db().execute("SELECT word FROM word_filters").fetchall()
        ):
            flash("Your join message contains a filtered word.", "error")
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
            updates = {"bio": bio, "profile_font": profile_font}
            if g.user["is_premium"]:
                updates["join_message"] = join_message
                updates["profile_song"] = profile_song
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
        "SELECT id, username, role, bio, avatar_filename, banner_filename, chat_banner, "
        "custom_tag, custom_tag_color, profile_background, name_gradient, "
        "profile_font, profile_song, join_message, is_premium, created_at "
        "FROM users WHERE id = ?",
        (g.user["id"],),
    ).fetchone()
    return render_template(
        "profile.html",
        profile_user=profile_user,
        editable=True,
        viewer_id=g.user["id"],
        viewer_coins=g.user["coins"],
        role_badges=ROLE_BADGES,
        profile_background_styles=PROFILE_BACKGROUND_STYLES,
        name_gradient_styles=NAME_GRADIENT_STYLES,
        name_gradient_colors=NAME_GRADIENT_COLORS,
        christmas_tag_names=CHRISTMAS_TAG_NAMES,
        profile_font_styles=PROFILE_FONT_STYLES,
        is_premium=bool(g.user["is_premium"]),
        chat_banner_styles=sorted(CHAT_BANNER_STYLES),
    )


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        theme_color = request.form.get("theme_color", "").strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", theme_color):
            flash("Choose a valid accent color.", "error")
        else:
            database = get_db()
            database.execute(
                "UPDATE users SET theme_color = ? WHERE id = ?",
                (theme_color, g.user["id"]),
            )
            database.commit()
            flash("Your settings have been saved.", "success")
            return redirect(url_for("settings"))
    return render_template(
        "settings.html", user=g.user, is_premium=bool(g.user["is_premium"])
    )


@app.get("/members/<username>")
@login_required
def member_profile(username):
    profile_user = get_db().execute(
        "SELECT id, username, role, bio, avatar_filename, banner_filename, "
        "custom_tag, custom_tag_color, profile_background, name_gradient, "
        "profile_font, profile_song, is_premium, created_at "
        "FROM users WHERE username = ? COLLATE NOCASE",
        (username,),
    ).fetchone()
    if profile_user is None:
        abort(404)
    return render_template(
        "profile.html",
        profile_user=profile_user,
        editable=profile_user["id"] == g.user["id"],
        viewer_id=g.user["id"],
        viewer_coins=g.user["coins"],
        role_badges=ROLE_BADGES,
        profile_background_styles=PROFILE_BACKGROUND_STYLES,
        name_gradient_styles=NAME_GRADIENT_STYLES,
        name_gradient_colors=NAME_GRADIENT_COLORS,
        christmas_tag_names=CHRISTMAS_TAG_NAMES,
        profile_font_styles=PROFILE_FONT_STYLES,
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
                if ban_is_active(user):
                    return redirect(url_for("banned"))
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


@app.get("/licenses")
def licenses():
    return render_template("licenses.html")


@app.get("/LICENSE")
def license_text():
    return send_from_directory(app.root_path, "LICENSE", mimetype="text/plain")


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
        elif username.casefold().startswith(("thinkbot", "triviabot")):
            error = "That username is reserved for Thinkbaby's trivia bot."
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
                        "INSERT INTO users (username, password_hash, role, email, coins) "
                        "VALUES (?, ?, 'Member', ?, 1000)",
                        (username, generate_password_hash(password), email or None),
                    )
                    if invitation is not None:
                        database.execute(
                            "UPDATE invitations SET used_by = ?, "
                            "used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                            "WHERE id = ?",
                            (cursor.lastrowid, invitation["id"]),
                        )
                    general = database.execute(
                        "SELECT id FROM channels WHERE slug = 'general'"
                    ).fetchone()
                    if general is not None:
                        bot = database.execute(
                            "SELECT id FROM users WHERE is_bot = 1 ORDER BY id LIMIT 1"
                        ).fetchone()
                        if bot is not None:
                            database.execute(
                                "INSERT INTO messages (user_id, channel_id, content) "
                                "VALUES (?, ?, ?)",
                                (
                                    bot["id"],
                                    general["id"],
                                    f"Welcome to Thinkbaby, @{username}! Say hello and type !help to meet me.",
                                ),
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


@app.get("/banned")
@login_required
def banned():
    database = get_db()
    if clear_expired_ban(database, g.user):
        g.user = database.execute(
            "SELECT * FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
    if not ban_is_active(g.user):
        return redirect(url_for("index"))
    issuer = None
    if g.user["ban_issued_by"]:
        issuer = database.execute(
            "SELECT username FROM users WHERE id = ?", (g.user["ban_issued_by"],)
        ).fetchone()
    appeal = database.execute(
        "SELECT * FROM ban_appeals WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (g.user["id"],),
    ).fetchone()
    return render_template(
        "banned.html",
        user=g.user,
        issuer=issuer,
        appeal=appeal,
        permanent=bool(g.user["ban_permanent"]),
        expires_at=g.user["ban_expires_at"],
        issued_at=g.user["banned_at"],
        reason=g.user["ban_reason"],
    )


@app.post("/api/appeals")
@login_required
def submit_appeal():
    if not ban_is_active(g.user):
        return jsonify(error="You are not banned."), 400
    data = request.get_json(silent=True) or {}
    text = (data.get("appeal") or "").strip() if isinstance(data, dict) else ""
    if not 10 <= len(text) <= 1000:
        return jsonify(error="Appeals must be between 10 and 1000 characters."), 400
    database = get_db()
    existing = database.execute(
        "SELECT 1 FROM ban_appeals WHERE user_id = ? AND status = 'pending'",
        (g.user["id"],),
    ).fetchone()
    if existing is not None:
        return jsonify(error="You already have a pending appeal."), 409
    try:
        database.execute(
            "INSERT INTO ban_appeals (user_id, ban_issued_at, ban_reason, appeal) "
            "VALUES (?, ?, ?, ?)",
            (g.user["id"], g.user["banned_at"], g.user["ban_reason"], text),
        )
        database.commit()
    except sqlite3.IntegrityError:
        database.rollback()
        return jsonify(error="You already have a pending appeal."), 409
    app.logger.info("Ban appeal submitted by user id %s", g.user["id"])
    return jsonify(result="Your appeal has been submitted to the owner.")


@app.get("/owner/appeals")
@staff_required("Owner")
def owner_appeals():
    database = get_db()
    appeals = database.execute(
        """
        SELECT ban_appeals.*, users.username, users.role, users.email,
               users.created_at AS user_created, users.banned_at AS user_banned_at,
               users.ban_permanent, users.ban_expires_at,
               issuer.username AS issuer_username
        FROM ban_appeals
        JOIN users ON users.id = ban_appeals.user_id
        LEFT JOIN users AS issuer ON issuer.id = users.ban_issued_by
        ORDER BY CASE ban_appeals.status WHEN 'pending' THEN 0 ELSE 1 END,
                 ban_appeals.id DESC
        """
    ).fetchall()
    return render_template(
        "owner_appeals.html", appeals=appeals, user=g.user, coins=g.user["coins"]
    )


@app.post("/api/owner/appeals/<int:appeal_id>/resolve")
@staff_required("Owner")
def resolve_appeal(appeal_id):
    data = request.get_json(silent=True) or {}
    decision = (data.get("decision") or "").strip().lower() if isinstance(data, dict) else ""
    note = (data.get("note") or "").strip()[:500] if isinstance(data, dict) else ""
    if decision not in {"approved", "rejected"}:
        return jsonify(error="Choose approve or reject."), 400
    database = get_db()
    appeal = database.execute(
        "SELECT * FROM ban_appeals WHERE id = ?", (appeal_id,)
    ).fetchone()
    if appeal is None:
        return jsonify(error="Appeal not found."), 404
    if appeal["status"] != "pending":
        return jsonify(error="This appeal was already reviewed."), 409
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    database.execute(
        "UPDATE ban_appeals SET status = ?, reviewed_by = ?, reviewed_at = ?, "
        "decision_note = ? WHERE id = ?",
        (decision, g.user["id"], now, note, appeal_id),
    )
    if decision == "approved":
        database.execute(
            "UPDATE users SET banned_at = NULL, ban_reason = '', ban_issued_by = NULL, "
            "ban_expires_at = NULL, ban_permanent = 0 WHERE id = ?",
            (appeal["user_id"],),
        )
    database.commit()
    record_moderation_action(
        appeal["user_id"],
        "appeal_approved" if decision == "approved" else "appeal_rejected",
        note or f"appeal {decision}",
    )
    app.logger.info(
        "Appeal %s %s by owner id %s", appeal_id, decision, g.user["id"]
    )
    return jsonify(
        result=(
            f"Appeal {decision}. The ban has been lifted."
            if decision == "approved"
            else f"Appeal {decision}."
        )
    )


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
    if channel["slug"] == "general" and not app.testing:
        start_scheduled_trivia(database, channel["id"])
    after = request.args.get("after", type=int)
    params = [channel["id"]]
    where = "messages.channel_id = ?"
    if after is not None:
        where += " AND messages.id > ?"
        params.append(after)
    rows = database.execute(
        f"""
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename, users.custom_tag, users.custom_tag_color,
               users.name_gradient, users.is_bot, users.is_premium,
               messages.badge,
               messages.content, messages.created_at, messages.deleted_at,
               channels.read_only AS channel_read_only,
               channels.is_owner_only AS channel_owner_only,
               messages.reply_to_id, reply_user.username AS reply_to_username,
               reply_message.content AS reply_to_content,
               reply_message.deleted_at AS reply_to_deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        JOIN channels ON channels.id = messages.channel_id
        LEFT JOIN messages AS reply_message
            ON reply_message.id = messages.reply_to_id
        LEFT JOIN users AS reply_user ON reply_user.id = reply_message.user_id
        WHERE {where}
        ORDER BY messages.id {'ASC' if after is not None else 'DESC'} LIMIT 100
        """,
        tuple(params),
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
    mention_usernames = active_mention_usernames(database)
    mention_pattern = build_mention_pattern(mention_usernames)
    for row in (rows if after is not None else reversed(rows)):
        message = message_dict(row, g.user["id"], g.user["role"])
        if filtered_words and any(
            contains_filtered_word(row["content"], word) for word in filtered_words
        ):
            message["content"] = "[Message hidden by your DM word filter]"
            message["filtered"] = True
        if (
            filtered_words
            and message["reply_to"]
            and any(
                contains_filtered_word(message["reply_to"]["content"], word)
                for word in filtered_words
            )
        ):
            message["reply_to"]["content"] = "[Message hidden by your DM word filter]"
        annotate_message_mentions(
            message, mention_pattern, g.user["username"], mention_usernames
        )
        messages.append(message)
    mark_channel_read(database, g.user["id"], channel["id"])
    return jsonify(
        messages=messages
    )


@app.post("/api/publish-update")
@login_required
def publish_update():
    if g.user["role"] != "Owner":
        return jsonify(error="Only an Owner can publish an update."), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Provide a version and release notes."), 400
    version = data.get("version")
    notes = data.get("notes")
    if (
        not isinstance(version, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,31}", version.strip())
        or not isinstance(notes, str)
        or not notes.strip()
        or len(notes.strip()) > 8000
    ):
        return jsonify(error="Provide a valid version and 1–8,000 characters of notes."), 400
    version = version.strip()
    notes = notes.strip()
    database = get_db()
    updates = database.execute(
        "SELECT id FROM channels WHERE slug = 'updates'"
    ).fetchone()
    if updates is None:
        app.logger.error("Cannot publish update: #updates channel is missing.")
        return jsonify(error="The #updates channel is unavailable."), 500
    database.execute("BEGIN IMMEDIATE")
    if database.execute(
        "SELECT 1 FROM release_updates WHERE version = ?", (version,)
    ).fetchone():
        database.rollback()
        return jsonify(error="That version has already been published."), 409
    message = database.execute(
        """
        INSERT INTO messages (user_id, channel_id, content, badge)
        VALUES (?, ?, ?, 'Update')
        """,
        (g.user["id"], updates["id"], f"Version {version}\n\n{notes}"),
    )
    database.execute(
        "INSERT INTO release_updates (version, message_id) VALUES (?, ?)",
        (version, message.lastrowid),
    )
    database.commit()
    return jsonify(result="Update published.", version=version), 201


def mark_channel_read(database, user_id, channel_id):
    latest = database.execute(
        "SELECT COALESCE(MAX(id), 0) FROM messages WHERE channel_id = ?",
        (channel_id,),
    ).fetchone()[0]
    existing = database.execute(
        "SELECT last_seen_message_id FROM channel_reads "
        "WHERE user_id = ? AND channel_id = ?",
        (user_id, channel_id),
    ).fetchone()
    if existing is None:
        database.execute(
            "INSERT INTO channel_reads (user_id, channel_id, last_seen_message_id) "
            "VALUES (?, ?, ?)",
            (user_id, channel_id, latest),
        )
    elif latest > existing["last_seen_message_id"]:
        database.execute(
            "UPDATE channel_reads SET last_seen_message_id = ? "
            "WHERE user_id = ? AND channel_id = ?",
            (latest, user_id, channel_id),
        )
    return latest


@app.get("/api/unread")
@login_required
def get_unread_channels():
    database = get_db()
    access_sql = (
        "WHERE (is_owner_only = 0 AND is_staff = 0 "
        "AND dm_user1 IS NULL AND dm_user2 IS NULL) "
        "OR (is_owner_only = 1 AND ? = 'Owner') "
        "OR (is_staff = 1 AND ? >= ?) "
        "OR dm_user1 = ? OR dm_user2 = ?"
    )
    params = (
        g.user["role"],
        ROLE_RANK[g.user["role"]],
        ROLE_RANK["Trial Mod"],
        g.user["id"],
        g.user["id"],
    )
    database.execute(
        "INSERT OR IGNORE INTO channel_reads (user_id, channel_id, last_seen_message_id) "
        "SELECT ?, id, COALESCE((SELECT MAX(id) FROM messages WHERE channel_id = channels.id), 0) "
        f"FROM channels {access_sql}",
        (g.user["id"],) + params,
    )
    rows = database.execute(
        "SELECT channels.slug AS slug, ("
        "SELECT COUNT(*) FROM messages WHERE messages.channel_id = channels.id "
        "AND messages.deleted_at IS NULL "
        "AND messages.id > channel_reads.last_seen_message_id) AS unread "
        f"FROM channels JOIN channel_reads ON channel_reads.user_id = ? "
        f"AND channel_reads.channel_id = channels.id {access_sql} "
        "ORDER BY channels.id",
        (g.user["id"],) + params,
    ).fetchall()
    database.commit()
    return jsonify(unread={row["slug"]: row["unread"] for row in rows})


@app.post("/api/channels/<channel_slug>/read")
@login_required
def mark_channel_read_route(channel_slug):
    database = get_db()
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    latest = mark_channel_read(database, g.user["id"], channel["id"])
    database.commit()
    return jsonify(channel=channel_slug, last_seen_message_id=latest)


def start_scheduled_trivia(database, channel_id):
    database.execute("BEGIN IMMEDIATE")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    database.execute(
        """
        UPDATE trivia_rounds SET status = 'expired'
        WHERE channel_id = ? AND status = 'active'
          AND julianday(created_at) <= julianday('now', '-2 minutes')
        """,
        (channel_id,),
    )
    active_round = database.execute(
        "SELECT id FROM trivia_rounds "
        "WHERE channel_id = ? AND status = 'active'",
        (channel_id,),
    ).fetchone()
    if active_round is not None:
        database.commit()
        return
    schedule = database.execute(
        "SELECT last_started_at FROM trivia_schedule WHERE channel_id = ?",
        (channel_id,),
    ).fetchone()
    if schedule is not None and database.execute(
        "SELECT julianday(?) > julianday('now', ?)",
        (
            schedule["last_started_at"],
            f"-{TRIVIA_INTERVAL_MINUTES} minutes",
        ),
    ).fetchone()[0]:
        database.commit()
        return
    bot = database.execute(
        "SELECT id FROM users WHERE is_bot = 1 ORDER BY id LIMIT 1"
    ).fetchone()
    if bot is None:
        database.rollback()
        raise RuntimeError("ThinkBot is not initialized.")
    question, choices, answer_index = secrets.choice(TRIVIA_ROUNDS)
    database.execute(
        """
        INSERT INTO trivia_rounds
            (channel_id, created_by, question, choices_json, answer_index)
        VALUES (?, ?, ?, ?, ?)
        """,
        (channel_id, bot["id"], question, json.dumps(choices), answer_index),
    )
    options = "  ".join(
        f"{letter}) {choice}" for letter, choice in zip("ABCD", choices)
    )
    post_trivia_bot_message(
        database,
        channel_id,
        f"🧠 ThinkBot trivia! {question}  {options}  "
        "Reply with !answer A-D within 2 minutes.",
    )
    database.execute(
        """
        INSERT INTO trivia_schedule (channel_id, last_started_at) VALUES (?, ?)
        ON CONFLICT(channel_id) DO UPDATE SET last_started_at = excluded.last_started_at
        """,
        (channel_id, now),
    )
    database.commit()


@app.post("/api/messages")
@login_required
def send_message():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Message text is required."), 400
    if g.user["muted_until"] is not None and g.user["role"] != "Owner":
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
    if channel["read_only"] and g.user["role"] != "Owner":
        return jsonify(error="This channel is read-only."), 403
    reply_to_id = data.get("reply_to_id")
    if reply_to_id is not None:
        if not isinstance(reply_to_id, int) or isinstance(reply_to_id, bool):
            return jsonify(error="Choose a valid message to reply to."), 400
        reply = database.execute(
            "SELECT id FROM messages WHERE id = ? AND channel_id = ?",
            (reply_to_id, channel["id"]),
        ).fetchone()
        if reply is None:
            return jsonify(error="That message cannot be replied to."), 400
    cursor = database.execute(
        "INSERT INTO messages (user_id, channel_id, content, reply_to_id) "
        "VALUES (?, ?, ?, ?)",
        (g.user["id"], channel["id"], content, reply_to_id),
    )
    database.execute(
        "UPDATE users SET xp = xp + 10 WHERE id = ?", (g.user["id"],)
    )
    reward = database.execute(
        """
        UPDATE users
        SET coins = coins + 5,
            last_coin_reward_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        WHERE id = ?
          AND (
              last_coin_reward_at IS NULL
              OR julianday(last_coin_reward_at) <= julianday('now', '-1 minute')
          )
        """,
        (g.user["id"],),
    )
    coins = database.execute(
        "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()["coins"]
    database.commit()
    row = database.execute(
        """
        SELECT messages.id, messages.user_id, users.username, users.role,
               users.avatar_filename, users.custom_tag, users.custom_tag_color,
               users.name_gradient, users.is_bot, users.is_premium,
               messages.badge,
               messages.content, messages.created_at, messages.deleted_at,
               channels.read_only AS channel_read_only,
               channels.is_owner_only AS channel_owner_only,
               messages.reply_to_id, reply_user.username AS reply_to_username,
               reply_message.content AS reply_to_content,
               reply_message.deleted_at AS reply_to_deleted_at
        FROM messages JOIN users ON users.id = messages.user_id
        JOIN channels ON channels.id = messages.channel_id
        LEFT JOIN messages AS reply_message
            ON reply_message.id = messages.reply_to_id
        LEFT JOIN users AS reply_user ON reply_user.id = reply_message.user_id
        WHERE messages.id = ?
        """,
        (cursor.lastrowid,),
    ).fetchone()
    message = message_dict(row, g.user["id"], g.user["role"])
    mention_usernames = active_mention_usernames(database)
    annotate_message_mentions(
        message,
        build_mention_pattern(mention_usernames),
        g.user["username"],
        mention_usernames,
    )
    return jsonify(
        message=message,
        coins=coins,
        coins_earned=reward.rowcount == 1,
    ), 201


def post_trivia_bot_message(database, channel_id, content):
    bot = database.execute(
        "SELECT id FROM users WHERE is_bot = 1"
    ).fetchone()
    if bot is None:
        raise RuntimeError("The trivia bot account has not been initialized.")
    database.execute(
        "INSERT INTO messages (user_id, channel_id, content) VALUES (?, ?, ?)",
        (bot["id"], channel_id, content),
    )


@app.post("/api/trivia")
@login_required
def trivia_command():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Choose a trivia command."), 400
    command = data.get("command")
    channel_slug = data.get("channel", "general")
    if not isinstance(command, str) or not isinstance(channel_slug, str):
        return jsonify(error="Choose a valid trivia command and channel."), 400
    command = command.strip()
    is_start = command.casefold() == "!trivia"
    answer_match = re.fullmatch(r"!answer\s+([a-d])", command, re.IGNORECASE)
    bot_command = re.fullmatch(
        r"!(help|coins|weather)(?:\s*)|!8ball(?:\s+(.+))?",
        command,
        re.IGNORECASE,
    )
    if not is_start and answer_match is None and bot_command is None:
        return jsonify(error="Use !help, !coins, !weather, !8ball <question>, !trivia, or !answer A-D."), 400
    if g.user["muted_until"] is not None:
        try:
            if datetime.fromisoformat(g.user["muted_until"]) > datetime.now(timezone.utc):
                return jsonify(error="You are muted."), 403
        except ValueError:
            pass

    database = get_db()
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    if (
        channel["dm_user1"] is not None
        or channel["is_staff"]
        or channel["is_owner_only"]
        or channel["read_only"]
    ):
        return jsonify(error="Trivia is only available in writable public channels."), 403

    database.execute("BEGIN IMMEDIATE")
    if is_start and g.user["role"] != "Owner":
        database.rollback()
        return jsonify(error="Only the Owner can start trivia."), 403
    if bot_command is not None:
        command_name = command.split(maxsplit=1)[0].casefold()
        if command_name == "!help":
            reply = "Try !coins, !weather, !8ball <question>, !answer A-D, or ask the Owner to start trivia with !trivia."
        elif command_name == "!coins":
            balance = database.execute(
                "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
            ).fetchone()["coins"]
            reply = f"You have {balance:,} coins."
        elif command_name == "!weather":
            reply = "Bikini Bottom forecast: sunny with scattered bubbles and a gentle sea breeze."
        elif bot_command.group(2):
            reply = secrets.choice(TRIVIA_ANSWERS)
        else:
            database.rollback()
            return jsonify(error="Ask a question after !8ball."), 400
        post_trivia_bot_message(database, channel["id"], reply)
        database.commit()
        return jsonify(result="ThinkBot replied.", coins=(
            database.execute(
                "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
            ).fetchone()["coins"]
        )), 200
    database.execute(
        """
        UPDATE trivia_rounds SET status = 'expired'
        WHERE channel_id = ? AND status = 'active'
          AND julianday(created_at) <= julianday('now', '-2 minutes')
        """,
        (channel["id"],),
    )
    if is_start:
        active_round = database.execute(
            "SELECT id FROM trivia_rounds "
            "WHERE channel_id = ? AND status = 'active'",
            (channel["id"],),
        ).fetchone()
        if active_round is not None:
            database.commit()
            return jsonify(error="A trivia round is already active. Answer with !answer A-D."), 409
        recent_start = database.execute(
            """
            SELECT 1 FROM trivia_rounds
            WHERE created_by = ?
              AND julianday(created_at) > julianday('now', '-30 seconds')
            """,
            (g.user["id"],),
        ).fetchone()
        if recent_start is not None:
            database.commit()
            return jsonify(error="Wait 30 seconds before starting another trivia round."), 429

        question, choices, answer_index = secrets.choice(TRIVIA_ROUNDS)
        database.execute(
            """
            INSERT INTO trivia_rounds
                (channel_id, created_by, question, choices_json, answer_index)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                channel["id"],
                g.user["id"],
                question,
                json.dumps(choices),
                answer_index,
            ),
        )
        options = "  ".join(
            f"{letter}) {choice}"
            for letter, choice in zip("ABCD", choices)
        )
        post_trivia_bot_message(
            database,
            channel["id"],
            f"🧠 Trivia time! {question}  {options}  "
            "Reply with !answer A-D within 2 minutes.",
        )
        database.commit()
        return jsonify(result="Trivia started! First correct answer wins."), 201

    round_row = database.execute(
        """
        SELECT id, question, choices_json, answer_index
        FROM trivia_rounds
        WHERE channel_id = ? AND status = 'active'
        """,
        (channel["id"],),
    ).fetchone()
    if round_row is None:
        database.commit()
        return jsonify(error="There is no active trivia round. Start one with !trivia."), 409

    answer_index = ord(answer_match.group(1).upper()) - ord("A")
    if answer_index != round_row["answer_index"]:
        database.commit()
        return jsonify(result="Not quite—try again.", correct=False)

    choices = json.loads(round_row["choices_json"])
    database.execute(
        "UPDATE trivia_rounds SET status = 'completed', winner_id = ? WHERE id = ?",
        (g.user["id"], round_row["id"]),
    )
    database.execute(
        "UPDATE users SET coins = coins + 50 WHERE id = ?",
        (g.user["id"],),
    )
    balance = database.execute(
        "SELECT coins FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()["coins"]
    post_trivia_bot_message(
        database,
        channel["id"],
        f"🎉 {g.user['username']} got it! The answer was "
        f"{choices[round_row['answer_index']]}. +50 coins!"
    )
    database.commit()
    return jsonify(
        result="Correct! ThinkBot announced the winner and awarded 50 coins.",
        correct=True,
        coins=balance,
    )


@app.get("/api/soundboard")
@login_required
def get_soundboard_events():
    channel_slug = request.args.get("channel", "general")
    channel = accessible_channel(
        get_db(), channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    raw_after = request.args.get("after")
    if raw_after is None:
        events = []
    else:
        try:
            after_id = int(raw_after)
        except ValueError:
            return jsonify(error="Choose a valid soundboard event cursor."), 400
        if after_id < 0:
            return jsonify(error="Choose a valid soundboard event cursor."), 400
        events = [
            dict(row)
            for row in get_db().execute(
                """
                SELECT soundboard_events.id, soundboard_events.user_id,
                       users.username, soundboard_events.sound_key
                FROM soundboard_events
                JOIN users ON users.id = soundboard_events.user_id
                WHERE soundboard_events.channel_id = ?
                  AND soundboard_events.id > ?
                ORDER BY soundboard_events.id LIMIT 50
                """,
                (channel["id"], after_id),
            ).fetchall()
        ]
    latest_event_id = get_db().execute(
        "SELECT COALESCE(MAX(id), 0) FROM soundboard_events WHERE channel_id = ?",
        (channel["id"],),
    ).fetchone()[0]
    return jsonify(events=events, latest_event_id=latest_event_id)


@app.post("/api/audio-consent")
@login_required
def save_audio_consent():
    database = get_db()
    database.execute(
        "UPDATE users SET audio_consent_at = COALESCE("
        "audio_consent_at, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) WHERE id = ?",
        (g.user["id"],),
    )
    database.commit()
    return jsonify(saved=True)


@app.post("/api/soundboard")
@staff_required("Admin")
def play_soundboard_sound():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose a sound and channel."), 400
    channel_slug = data.get("channel", "general")
    sound_key = data.get("sound_key")
    if not isinstance(channel_slug, str):
        return jsonify(error="Choose a valid channel."), 400
    if not isinstance(sound_key, str) or sound_key not in SOUNDBOARD_SOUNDS:
        return jsonify(error="Choose a valid soundboard sound."), 400
    database = get_db()
    channel = accessible_channel(
        database, channel_slug, g.user["id"], g.user["role"]
    )
    if channel is None:
        return jsonify(error="Channel not found or you do not have access."), 404
    if channel["read_only"] and g.user["role"] != "Owner":
        return jsonify(error="This channel is read-only."), 403
    database.execute("BEGIN IMMEDIATE")
    latest_event = database.execute(
        "SELECT created_at FROM soundboard_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if latest_event is not None and g.user["username"].casefold() != "titus":
        last_played_at = datetime.fromisoformat(
            latest_event["created_at"].replace("Z", "+00:00")
        )
        elapsed = (datetime.now(timezone.utc) - last_played_at).total_seconds()
        if elapsed < 60:
            retry_after = max(1, int(60 - elapsed) + 1)
            database.rollback()
            return jsonify(
                error=f"Soundboard cooldown: try again in {retry_after} seconds.",
                retry_after=retry_after,
            ), 429
    cursor = database.execute(
        "INSERT INTO soundboard_events (channel_id, user_id, sound_key) "
        "VALUES (?, ?, ?)",
        (channel["id"], g.user["id"], sound_key),
    )
    database.commit()
    return jsonify(event_id=cursor.lastrowid), 201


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
        "SELECT id, username FROM users "
        "WHERE id = ? AND banned_at IS NULL AND is_bot = 0",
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
        """
        SELECT messages.user_id, messages.deleted_at,
               channels.read_only, channels.is_owner_only
        FROM messages JOIN channels ON channels.id = messages.channel_id
        WHERE messages.id = ?
        """,
        (message_id,),
    ).fetchone()
    if row is None:
        return jsonify(error="Message not found."), 404
    if (
        (row["read_only"] or row["is_owner_only"])
        and g.user["role"] != "Owner"
    ):
        return jsonify(error="You cannot modify messages in this channel."), 403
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
        SELECT id, username, role, avatar_filename, chat_banner, custom_tag,
               custom_tag_color, name_gradient, is_premium, last_seen_at
        FROM users
        WHERE banned_at IS NULL AND is_bot = 0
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
    online = [item for item in users if item["online"]]
    offline = [item for item in users if not item["online"]][:50]
    return jsonify(users=online + offline)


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
            if image.width > 2048 or image.height > 2048:
                return jsonify(error="Emoji images must be 2048 pixels or smaller on each side."), 400
            image_format = image.format
            if image_format not in Image.registered_extensions().values():
                return jsonify(error="This image format is not supported."), 400
            image.load()
            encoded, extension = encode_custom_emoji(image)
    except ValueError as error:
        if "20 megapixels" in str(error):
            return jsonify(error=str(error)), 400
        return jsonify(error="The selected file is not a supported or readable image."), 400
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return jsonify(error="The selected file is not a supported or readable image."), 400
    stored_name = f"emoji-{uuid.uuid4().hex}.{extension}"
    with open(os.path.join(app.config["UPLOAD_FOLDER"], stored_name), "wb") as image_file:
        image_file.write(encoded)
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
          AND (? = 'Owner' OR channel_id NOT IN (
              SELECT id FROM channels WHERE read_only = 1 OR is_owner_only = 1
          ))
        """,
        (g.user["id"], target["id"], g.user["role"]),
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
            "SELECT messages.id, messages.user_id, users.role, "
            "channels.read_only, channels.is_owner_only "
            "FROM messages JOIN users ON users.id = messages.user_id "
            "JOIN channels ON channels.id = messages.channel_id "
            "WHERE messages.id = ?",
            (int(args[0]),),
        ).fetchone()
        if message is None:
            return jsonify(error="Message not found."), 404
        if (
            (message["read_only"] or message["is_owner_only"])
            and g.user["role"] != "Owner"
        ):
            return jsonify(error="You cannot modify messages in this channel."), 403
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
                  AND (? = 'Owner' OR channel_id NOT IN (
                      SELECT id FROM channels WHERE read_only = 1 OR is_owner_only = 1
                  ))
                ORDER BY id DESC LIMIT ?
            )
            """,
            (g.user["id"], target["id"], g.user["role"], count),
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
            "SELECT id, username, role FROM users "
            "WHERE username=? COLLATE NOCASE AND is_bot = 0",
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
            if command == "/unban":
                database.execute(
                    "UPDATE users SET banned_at=NULL, ban_reason='', ban_issued_by=NULL, "
                    "ban_expires_at=NULL, ban_permanent=0 WHERE id=?",
                    (target["id"],),
                )
                database.commit()
                record_moderation_action(
                    target["id"], "unban", f"unbanned {target['username']}"
                )
                return jsonify(result=f"{target['username']} was unbanned.")
            rest = args[1:]
            permanent = True
            duration = None
            if rest and (
                rest[0].lower() in {"perm", "permanent"}
                or parse_duration(rest[0]) is not None
            ):
                token = rest[0]
                rest = rest[1:]
                if token.lower() in {"perm", "permanent"}:
                    permanent = True
                else:
                    duration = parse_duration(token)
                    permanent = False
            reason = " ".join(rest).strip()
            if not reason:
                return jsonify(
                    error="A reason is required: /ban <username> [perm|<duration>] <reason>"
                ), 400
            now = datetime.now(timezone.utc)
            expires_at = (
                (now + duration).isoformat(timespec="seconds") if duration else None
            )
            changed = database.execute(
                "UPDATE users SET banned_at=?, ban_reason=?, ban_issued_by=?, "
                "ban_expires_at=?, ban_permanent=? WHERE id=?",
                (
                    now.isoformat(timespec="seconds"),
                    reason[:500],
                    g.user["id"],
                    expires_at,
                    1 if permanent else 0,
                    target["id"],
                ),
            ).rowcount
            if changed:
                bot = database.execute(
                    "SELECT id FROM users WHERE is_bot = 1 ORDER BY id LIMIT 1"
                ).fetchone()
                general = database.execute(
                    "SELECT id FROM channels WHERE slug = 'general'"
                ).fetchone()
                if bot is not None and general is not None:
                    database.execute(
                        """
                        INSERT INTO messages (user_id, channel_id, content, badge)
                        VALUES (?, ?, ?, 'Moderation')
                        """,
                        (
                            bot["id"],
                            general["id"],
                            f"🔨 {target['username']} has been banned by "
                            f"{g.user['username']}. Reason: {reason[:300]}",
                        ),
                    )
            database.commit()
            details = f"banned {target['username']}: {reason[:300]}"
            record_moderation_action(target["id"], "ban", details)
            return jsonify(result=f"{target['username']} was banned.")

    if command == "/role":
        if actor_rank < ROLE_RANK["Admin"]:
            return jsonify(error="Only Admins and above can change roles."), 403
        role_args = command_line.split()[1:]
        if len(role_args) < 2:
            return jsonify(
                error="Usage: /role <username> <role> [1-7 trial days]"
            ), 400
        username = role_args[0]
        role_parts = role_args[1:]
        days = None
        if role_parts[-1].isdigit():
            days = int(role_parts.pop())
        role = " ".join(role_parts)
        if role not in ROLE_NAMES:
            return jsonify(error="Choose a valid role."), 400
        is_owner = g.user["role"] == "Owner"
        if not is_owner and (
            role == "Owner" or ROLE_RANK[role] >= actor_rank
        ):
            return jsonify(error="You cannot assign that role."), 403
        target = database.execute(
            "SELECT id, role FROM users WHERE username=? COLLATE NOCASE",
            (username,),
        ).fetchone()
        if target is None:
            return jsonify(error="User not found."), 404
        if is_owner and target["id"] == g.user["id"] and role != "Owner":
            return jsonify(error="You cannot change your own Owner role."), 403
        if not is_owner and (
            target["role"] == "Owner" or ROLE_RANK[target["role"]] >= actor_rank
        ):
            return jsonify(error="You can only manage users below your role."), 403
        if is_owner and target["role"] == "Owner" and role != "Owner":
            owners = database.execute(
                "SELECT COUNT(*) AS count FROM users WHERE role = 'Owner'"
            ).fetchone()["count"]
            if owners <= 1:
                return jsonify(error="The last Owner cannot be demoted."), 403
        trial_mod_until = None
        if role == "Trial Mod":
            if days is None or not 1 <= days <= 7:
                return jsonify(
                    error="Usage: /role <username> Trial Mod <1-7 days>"
                ), 400
            trial_mod_until = (
                datetime.now(timezone.utc) + timedelta(days=days)
            ).isoformat(timespec="seconds")
        elif days is not None:
            return jsonify(error="Only Trial Mod roles accept a duration."), 400
        database.execute(
            "UPDATE users SET role=?, trial_mod_until=? WHERE id=?",
            (role, trial_mod_until, target["id"]),
        )
        if role == "Owner":
            grant_owner_entitlements(database, target["id"])
        database.commit()
        record_moderation_action(
            target["id"], "role", f"changed {username} to {role}"
        )
        return jsonify(result=f"{username} is now {role}.")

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
        accounts.append((username, generate_password_hash(password), "Owner", 10000))

    try:
        database.execute("BEGIN IMMEDIATE")
        database.executemany(
            "INSERT INTO users (username, password_hash, role, coins) "
            "VALUES (?, ?, ?, ?)",
            accounts,
        )
        database.execute(
            "UPDATE users SET avatar_filename = 'thinkbaby.png' "
            "WHERE username = ? COLLATE NOCASE AND avatar_filename = ''",
            ("Titus",),
        )
        for owner in database.execute(
            "SELECT id FROM users WHERE username COLLATE NOCASE IN (?, ?)",
            OWNER_USERNAMES,
        ).fetchall():
            grant_owner_entitlements(database, owner["id"])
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

@app.get("/premium/")
@login_required
def premium():
    return render_template(
        "premium.html",
        user=g.user,
        stripe_checkout_available=bool(stripe.api_key and STRIPE_PRICE_ID),
    )


@app.route("/premium/checkout", methods=["POST"])
def premium_checkout():
    user_id = session.get("user_id")
    if not user_id:
        flash("Please log in before upgrading to Premium.", "error")
        return redirect(url_for("login"))

    if not stripe.api_key or not STRIPE_PRICE_ID:
        flash("Payments are not configured yet.", "error")
        return redirect(request.referrer or "/")

    base_url = request.url_root.rstrip("/")
    if base_url.startswith("http://") and "localhost" not in base_url and "127.0.0.1" not in base_url:
        base_url = "https://" + base_url[len("http://"):]

    checkout_session = stripe.checkout.Session.create(
        line_items=[{"price": STRIPE_PRICE_ID, "quantity": 1}],
        mode="subscription",
        client_reference_id=str(user_id),
        success_url=base_url + "/premium/success?session_id={CHECKOUT_SESSION_ID}",
        cancel_url=base_url + "/",
    )
    
    return redirect(checkout_session.url, code=303)


@app.route("/premium/success")
def premium_success():
    session_id = request.args.get("session_id")
    if not session_id:
        abort(400)

    checkout_session = stripe.checkout.Session.retrieve(session_id)
    if checkout_session.payment_status == "paid":
        user_id = checkout_session.client_reference_id or session.get("user_id")
        if user_id:
            db = get_db()
            db.execute(
                "UPDATE users SET is_premium = 1 WHERE id = ?",
                (int(user_id),),
            )
            db.commit()
            flash("Welcome to Thinkbaby Premium!", "success")
    else:
        flash("Payment was not completed.", "error")

    return redirect("/")
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=False)