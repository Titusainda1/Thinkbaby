import hashlib
import io
import os
import sqlite3
import tempfile
import unittest

import app as thinkbaby
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash


class CommunityFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "thinkbaby.sqlite3")
        thinkbaby.app.config.update(
            DATABASE=self.database_path,
            SECRET_KEY="test-secret",
            TESTING=True,
        )
        with thinkbaby.app.app_context():
            thinkbaby.init_db()
            database = thinkbaby.get_db()
            self.owner_id = database.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("Titus", generate_password_hash("test-password"), "Owner"),
            ).lastrowid
            self.member_id = database.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("MemberOne", generate_password_hash("test-password"), "Member"),
            ).lastrowid
            database.commit()

        self.client = thinkbaby.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = self.owner_id
            session["_csrf_token"] = "test-csrf-token"

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_anonymous_client(self):
        client = thinkbaby.app.test_client()
        with client.session_transaction() as session:
            session["_csrf_token"] = "register-csrf-token"
        return client

    def create_member_client(self):
        client = thinkbaby.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.member_id
            session["_csrf_token"] = "member-csrf-token"
        return client

    def test_messages_are_separated_by_channel(self):
        response = self.client.post(
            "/api/messages",
            json={"content": "An idea", "channel": "ideas"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["message"]["profile_url"], "/members/Titus")
        ideas = self.client.get("/api/messages?channel=ideas").get_json()["messages"]
        general = self.client.get("/api/messages?channel=general").get_json()["messages"]
        self.assertEqual([message["content"] for message in ideas], ["An idea"])
        self.assertEqual(general, [])

    def test_owner_can_update_member_role(self):
        response = self.client.post(
            "/api/roles",
            json={"username": "MemberOne", "role": "Moderator"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["role"], "Moderator")

    def test_owner_can_assign_timed_trial_moderator(self):
        response = self.client.post(
            "/api/roles",
            json={"username": "MemberOne", "role": "Trial Mod", "days": 3},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT role, trial_mod_until FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
        self.assertEqual(row["role"], "Trial Mod")
        self.assertIsNotNone(row["trial_mod_until"])

    def test_trial_duration_must_be_between_one_and_seven_days(self):
        response = self.client.post(
            "/api/roles",
            json={"username": "MemberOne", "role": "Trial Mod", "days": 8},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 400)

    def test_moderator_cannot_assign_roles(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            moderator_id = database.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("ModOne", generate_password_hash("test-password"), "Moderator"),
            ).lastrowid
            database.commit()
        client = thinkbaby.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = moderator_id
            session["_csrf_token"] = "mod-csrf-token"
        response = client.post(
            "/api/roles",
            json={"username": "MemberOne", "role": "Trial Mod", "days": 2},
            headers={"X-CSRF-Token": "mod-csrf-token"},
        )
        self.assertEqual(response.status_code, 403)

    def test_owner_slash_command_can_warn_member(self):
        response = self.client.post(
            "/api/commands",
            json={"command": "/warn MemberOne Test warning"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        with thinkbaby.app.app_context():
            warning = thinkbaby.get_db().execute(
                "SELECT reason FROM warnings WHERE user_id = ?", (self.member_id,)
            ).fetchone()
        self.assertEqual(warning["reason"], "Test warning")

    def test_owner_can_equip_shop_tag(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            item_id = database.execute(
                "INSERT INTO shop_items (name, emoji, description) "
                "VALUES ('Cozy', '☁️', 'Calm tag')"
            ).lastrowid
            database.commit()
        response = self.client.post(
            "/api/shop/select",
            json={"item_id": item_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["tag"], "Cozy")

    def test_owner_can_create_emojis_from_image_formats(self):
        for index, image_format in enumerate(("BMP", "JPEG", "GIF", "TIFF", "PNG")):
            with self.subTest(image_format=image_format):
                image_data = io.BytesIO()
                Image.new("RGB", (128, 128), (index * 30, 80, 120)).save(
                    image_data, format=image_format
                )
                image_data.seek(0)
                response = self.client.post(
                    "/api/emojis",
                    data={
                        "name": f"image{index}",
                        "emoji": (image_data, f"source.{image_format.lower()}"),
                    },
                    headers={"X-CSRF-Token": "test-csrf-token"},
                )
                self.assertEqual(response.status_code, 201, response.get_json())
                emoji = self.client.get(response.get_json()["url"])
                try:
                    self.assertEqual(emoji.status_code, 200)
                    self.assertEqual(
                        emoji.mimetype,
                        "image/gif" if image_format == "GIF" else "image/png",
                    )
                finally:
                    emoji.close()

    def test_emoji_creator_rejects_non_image_files(self):
        response = self.client.post(
            "/api/emojis",
            data={
                "name": "notimage",
                "emoji": (io.BytesIO(b"not an image"), "notes.txt"),
            },
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 400)

    def test_member_can_submit_report(self):
        response = self.client.post(
            "/api/reports",
            json={"target_id": self.member_id, "reason": "Needs review"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201)

    def test_owner_can_read_presence_and_owner_actions(self):
        presence = self.client.get("/api/presence")
        self.assertEqual(presence.status_code, 200)
        self.assertIn("users", presence.get_json())
        actions = self.client.get("/api/owner/actions")
        self.assertEqual(actions.status_code, 200)
        self.assertIn("actions", actions.get_json())

    def test_staff_channel_is_private_to_staff(self):
        response = self.create_member_client().get("/?channel=staff")
        self.assertEqual(response.status_code, 404)
        response = self.create_member_client().get("/api/messages?channel=staff")
        self.assertEqual(response.status_code, 404)

    def test_direct_messages_are_private_and_can_be_filtered_per_user(self):
        owner_dm = self.client.post(
            "/api/dms",
            json={"user_id": self.member_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(owner_dm.status_code, 200)
        channel = owner_dm.get_json()["channel"]
        member_client = self.create_member_client()
        sent = member_client.post(
            "/api/messages",
            json={"content": "spoiler details", "channel": channel},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(sent.status_code, 201)
        filtered = self.client.post(
            f"/api/dms/{channel}/filters",
            json={"word": "spoiler"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(filtered.status_code, 201)
        owner_messages = self.client.get(
            f"/api/messages?channel={channel}"
        ).get_json()["messages"]
        member_messages = member_client.get(
            f"/api/messages?channel={channel}"
        ).get_json()["messages"]
        self.assertEqual(owner_messages[0]["content"], "[Message hidden by your DM word filter]")
        self.assertEqual(member_messages[0]["content"], "spoiler details")

    def test_staff_word_filter_blocks_matching_messages(self):
        added = self.client.post(
            "/api/word-filters",
            json={"word": "blocked phrase"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(added.status_code, 201)
        response = self.client.post(
            "/api/messages",
            json={"content": "This has a BLOCKED   PHRASE inside"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 400)

    def test_owner_password_can_be_reset_with_a_hidden_prompt(self):
        password = "new-owner-password"
        result = thinkbaby.app.test_cli_runner().invoke(
            args=["reset-owner-password", "--username", "Titus"],
            input=password + "\n" + password + "\n",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn(password, result.output)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT password_hash FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()
        self.assertTrue(check_password_hash(row["password_hash"], password))

    def test_owner_password_reset_rejects_short_password(self):
        result = thinkbaby.app.test_cli_runner().invoke(
            args=["reset-owner-password", "--username", "Titus"],
            input="short\nshort\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("at least 12 characters", result.output)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT password_hash FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()
        self.assertTrue(check_password_hash(row["password_hash"], "test-password"))

    def test_profile_bio_can_be_saved(self):
        response = self.client.post(
            "/profile",
            data={"bio": "Hello there", "csrf_token": "test-csrf-token"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Hello there", response.data)

    def test_personal_settings_can_save_accent_color(self):
        response = self.client.post(
            "/settings",
            data={"theme_color": "#20c997", "csrf_token": "test-csrf-token"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT theme_color FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()
        self.assertEqual(row["theme_color"], "#20c997")

    def test_public_registration_accepts_no_email(self):
        client = self.create_anonymous_client()
        response = client.post(
            "/register",
            data={
                "username": "OpenSignup",
                "password": "long-enough-password",
                "email": "",
                "csrf_token": "register-csrf-token",
            },
        )
        self.assertEqual(response.status_code, 302)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT email FROM users WHERE username = ?", ("OpenSignup",)
            ).fetchone()
        self.assertIsNone(row["email"])

    def test_optional_email_is_stored_privately(self):
        client = self.create_anonymous_client()
        response = client.post(
            "/register",
            data={
                "username": "EmailSignup",
                "password": "long-enough-password",
                "email": "Person@Example.com",
                "csrf_token": "register-csrf-token",
            },
        )
        self.assertEqual(response.status_code, 302)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT email FROM users WHERE username = ?", ("EmailSignup",)
            ).fetchone()
        self.assertEqual(row["email"], "person@example.com")
        self.assertNotIn(b"person@example.com", client.get("/profile").data)

    def test_invalid_optional_email_is_rejected(self):
        client = self.create_anonymous_client()
        response = client.post(
            "/register",
            data={
                "username": "BadEmail",
                "password": "long-enough-password",
                "email": "not-an-email",
                "csrf_token": "register-csrf-token",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Enter a valid email address", response.data)

    def test_invitation_code_remains_optional_and_one_time(self):
        code = "one-time-code"
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "INSERT INTO invitations (code_hash, created_by) VALUES (?, ?)",
                (
                    hashlib.sha256(code.encode("utf-8")).hexdigest(),
                    self.owner_id,
                ),
            )
            thinkbaby.get_db().commit()
        client = self.create_anonymous_client()
        response = client.post(
            "/register",
            data={
                "invite": code,
                "username": "InvitedSignup",
                "password": "long-enough-password",
                "csrf_token": "register-csrf-token",
            },
        )
        self.assertEqual(response.status_code, 302)
        with thinkbaby.app.app_context():
            invitation = thinkbaby.get_db().execute(
                "SELECT used_by FROM invitations WHERE code_hash = ?",
                (hashlib.sha256(code.encode("utf-8")).hexdigest(),),
            ).fetchone()
        self.assertIsNotNone(invitation["used_by"])

    def test_channel_page_uses_image_branding_and_role_tools(self):
        response = self.client.get("/?channel=introductions")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Owner tools", response.data)
        self.assertIn(b"THINKBABY COMMUNITY", response.data)
        image = self.client.get("/static/thinkbaby.png")
        try:
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.mimetype, "image/png")
            self.assertTrue(image.data.startswith(b"\x89PNG\r\n\x1a\n"))
        finally:
            image.close()

    def test_existing_messages_migrate_to_general(self):
        legacy_path = os.path.join(self.temp_dir.name, "legacy.sqlite3")
        database = sqlite3.connect(legacy_path)
        with database:
            database.executescript(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT '',
                    deleted_at TEXT,
                    deleted_by INTEGER
                );
                INSERT INTO users (id, username, password_hash, role)
                    VALUES (1, 'Legacy', 'hash', 'Member');
                INSERT INTO messages (id, user_id, content)
                    VALUES (1, 1, 'Kept message');
                """
            )
        database.close()

        thinkbaby.app.config["DATABASE"] = legacy_path
        with thinkbaby.app.app_context():
            thinkbaby.init_db()
            row = thinkbaby.get_db().execute(
                """
                SELECT messages.content, channels.slug
                FROM messages JOIN channels ON channels.id = messages.channel_id
                WHERE messages.id = 1
                """
            ).fetchone()
            user_columns = {
                column["name"]
                for column in thinkbaby.get_db().execute("PRAGMA table_info(users)")
            }
        self.assertEqual((row["content"], row["slug"]), ("Kept message", "general"))
        self.assertIn("email", user_columns)


if __name__ == "__main__":
    unittest.main()
