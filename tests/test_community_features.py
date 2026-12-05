import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import app as thinkbaby
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash


class CommunityFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "thinkbaby.sqlite3")
        self.upload_dir = os.path.join(self.temp_dir.name, "uploads")
        os.makedirs(self.upload_dir)
        thinkbaby.app.config.update(
            DATABASE=self.database_path,
            UPLOAD_FOLDER=self.upload_dir,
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

    def test_trivia_bot_starts_a_round_and_announces_the_first_correct_answer(self):
        response = self.client.post(
            "/api/trivia",
            json={"command": "!trivia", "channel": "general"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201)
        messages = self.client.get("/api/messages?channel=general").get_json()["messages"]
        self.assertEqual(messages[-1]["username"], "TriviaBot")
        self.assertTrue(messages[-1]["is_bot"])
        self.assertIn("!answer A-D", messages[-1]["content"])

        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            round_row = database.execute(
                "SELECT answer_index FROM trivia_rounds WHERE status = 'active'"
            ).fetchone()
            answer = "ABCD"[round_row["answer_index"]]

        member = self.create_member_client()
        wrong_answer = chr((ord(answer) - ord("A") + 1) % 4 + ord("A"))
        wrong = member.post(
            "/api/trivia",
            json={"command": f"!answer {wrong_answer}", "channel": "general"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertFalse(wrong.get_json()["correct"])
        correct = member.post(
            "/api/trivia",
            json={"command": f"!answer {answer}", "channel": "general"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertTrue(correct.get_json()["correct"])
        messages = member.get("/api/messages?channel=general").get_json()["messages"]
        self.assertIn("MemberOne got it", messages[-1]["content"])

    def test_tips_transfer_coins_and_reject_self_or_unaffordable_tips(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute("UPDATE users SET coins = 50 WHERE id = ?", (self.owner_id,))
            database.commit()

        tip = self.client.post(
            "/api/tips",
            json={"recipient_id": self.member_id, "amount": 20},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(tip.status_code, 201)
        self.assertEqual(tip.get_json()["coins"], 30)
        self.assertEqual(tip.get_json()["recipient"], "MemberOne")

        self_tip = self.client.post(
            "/api/tips",
            json={"recipient_id": self.owner_id, "amount": 1},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        unaffordable = self.client.post(
            "/api/tips",
            json={"recipient_id": self.member_id, "amount": 31},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(self_tip.status_code, 400)
        self.assertEqual(unaffordable.status_code, 409)
        with thinkbaby.app.app_context():
            balances = thinkbaby.get_db().execute(
                "SELECT id, coins FROM users WHERE id IN (?, ?)",
                (self.owner_id, self.member_id),
            ).fetchall()
            self.assertEqual({row["id"]: row["coins"] for row in balances}, {
                self.owner_id: 30,
                self.member_id: 20,
            })

    def test_coin_and_shop_migrations_apply_once_without_removing_items(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "DELETE FROM app_migrations WHERE name IN "
                "('everyone_coin_balance_1000_v1', 'shop_prices_2000_5000_v1')"
            )
            database.execute(
                "UPDATE users SET coins = 73, avatar_filename = ?, "
                "banner_filename = ? WHERE id = ?",
                ("avatar-titus.webp", "banner-titus.webp", self.owner_id),
            )
            database.execute(
                "UPDATE users SET coins = 29 WHERE id = ?", (self.member_id,)
            )
            legacy_item_id = database.execute(
                "INSERT INTO shop_items (name, description, cost) "
                "VALUES ('Legacy sticker', 'Keep this item', 25)"
            ).lastrowid
            database.execute(
                "INSERT INTO user_shop_items (user_id, item_id) VALUES (?, ?)",
                (self.owner_id, legacy_item_id),
            )
            database.execute(
                "INSERT INTO custom_emojis (name, filename, created_by) "
                "VALUES ('legacy_sticker', 'legacy-sticker.png', ?)",
                (self.owner_id,),
            )
            database.commit()
            thinkbaby.init_db()
            first_owner_coins = database.execute(
                "SELECT coins FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["coins"]
            database.execute(
                "UPDATE users SET coins = 1234 WHERE id = ?", (self.owner_id,)
            )
            database.execute(
                "UPDATE shop_items SET cost = 3200 WHERE id = ?", (legacy_item_id,)
            )
            database.commit()
            thinkbaby.init_db()
            owner = database.execute(
                "SELECT coins, avatar_filename, banner_filename FROM users WHERE id = ?",
                (self.owner_id,),
            ).fetchone()
            member_coins = database.execute(
                "SELECT coins FROM users WHERE id = ?", (self.member_id,)
            ).fetchone()["coins"]
            item_cost = database.execute(
                "SELECT cost FROM shop_items WHERE id = ?", (legacy_item_id,)
            ).fetchone()["cost"]
            ownership_count = database.execute(
                "SELECT COUNT(*) FROM user_shop_items WHERE user_id = ? AND item_id = ?",
                (self.owner_id, legacy_item_id),
            ).fetchone()[0]
            sticker_count = database.execute(
                "SELECT COUNT(*) FROM custom_emojis WHERE name = 'legacy_sticker'"
            ).fetchone()[0]
            new_backgrounds = database.execute(
                "SELECT COUNT(*) FROM shop_items WHERE item_type = 'background' "
                "AND style_key IN ('forest', 'rose', 'cosmic')"
            ).fetchone()[0]
            new_gradients = database.execute(
                "SELECT COUNT(*) FROM shop_items WHERE item_type = 'name_gradient' "
                "AND style_key IN ('berry', 'galaxy')"
            ).fetchone()[0]
        self.assertEqual(first_owner_coins, 1000)
        self.assertEqual(owner["coins"], 1234)
        self.assertEqual(owner["avatar_filename"], "avatar-titus.webp")
        self.assertEqual(owner["banner_filename"], "banner-titus.webp")
        self.assertEqual(member_coins, 1000)
        self.assertEqual(item_cost, 3200)
        self.assertEqual(ownership_count, 1)
        self.assertEqual(sticker_count, 1)
        self.assertEqual(new_backgrounds, 3)
        self.assertEqual(new_gradients, 2)

    def test_new_balance_reset_is_one_time_and_sets_every_account_to_1000(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET coins = 73 WHERE id IN (?, ?)",
                (self.owner_id, self.member_id),
            )
            database.execute(
                "DELETE FROM app_migrations WHERE name = 'everyone_coin_balance_1000_v2'"
            )
            database.commit()
            thinkbaby.init_db()
            balances = database.execute(
                "SELECT coins FROM users WHERE id IN (?, ?)",
                (self.owner_id, self.member_id),
            ).fetchall()
            database.execute(
                "UPDATE users SET coins = 123 WHERE id = ?", (self.owner_id,)
            )
            database.commit()
            thinkbaby.init_db()
            owner_balance = database.execute(
                "SELECT coins FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["coins"]
        self.assertEqual({row["coins"] for row in balances}, {1000})
        self.assertEqual(owner_balance, 123)

    def test_shop_contains_pronoun_and_festive_tags_but_hides_retired_tags(self):
        page = self.client.get("/shop")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"He / Him", page.data)
        self.assertIn(b"She / Her", page.data)
        self.assertIn(b"Tungtung Gold", page.data)
        self.assertIn(b"Reindeer", page.data)
        self.assertNotIn(b"Christmas: Reindeer", page.data)
        self.assertIn(b"Christmas Glow Name", page.data)
        self.assertIn(b"Profile banners", page.data)
        self.assertIn(b"Profile Backgrounds", page.data)
        self.assertIn(b"Country Flags", page.data)
        self.assertIn(b"Name colors", page.data)
        self.assertIn(b"Tags", page.data)
        self.assertIn(b'<details class="tag-creator">', page.data)
        for banner_name in (
            "Category 5 Hurricane",
            "Supercell Thunderstorm",
            "Blizzard Whiteout",
            "Golden Hour Sunshine",
            "Midnight Drizzle",
        ):
            self.assertIn(banner_name.encode(), page.data)
        self.assertIn(b'data-shop-section="country_flag"', page.data)
        self.assertIn(b'data-section="country_flag"', page.data)
        self.assertIn(b"circle-flags:", page.data)
        self.assertIn(b"live-nameplate-avatar", page.data)
        self.assertIn(b"regionNames.of(code)", page.data)
        self.assertIn(b"data-equipped=", page.data)
        self.assertNotIn(b"Stargazer", page.data)
        self.assertNotIn(b"Grey Thinker", page.data)
        with thinkbaby.app.app_context():
            thinkbaby.init_db()
            database = thinkbaby.get_db()
            christmas_tags = database.execute(
                "SELECT COUNT(*) FROM shop_items "
                "WHERE item_type = 'tag' AND name IN "
                "('Snowflake', 'Holly', 'Candy Cane', 'North Star', 'Evergreen', "
                "'Cranberry', 'Tinsel', 'Mistletoe', 'Yuletide', 'Icicle', "
                "'Pinecone', 'Hollyberry', 'Giftwrap', 'Jingle Bell', 'Reindeer')"
            ).fetchone()[0]
            premium_colors = database.execute(
                "SELECT COUNT(*) FROM shop_items "
                "WHERE item_type = 'name_gradient' AND is_premium = 1"
            ).fetchone()[0]
            banner_count = database.execute(
                "SELECT COUNT(*) FROM shop_items WHERE item_type = 'chat_banner'"
            ).fetchone()[0]
            weather_banner_prices = {
                row["style_key"]: row["cost"]
                for row in database.execute(
                    "SELECT style_key, cost FROM shop_items "
                    "WHERE item_type = 'chat_banner' AND style_key IN (?, ?, ?, ?, ?)",
                    (
                        "banner-category-5-hurricane",
                        "banner-supercell-thunderstorm",
                        "banner-blizzard-whiteout",
                        "banner-golden-hour-sunshine",
                        "banner-midnight-drizzle",
                    ),
                ).fetchall()
            }
        self.assertEqual(christmas_tags, 15)
        self.assertEqual(premium_colors, 15)
        self.assertEqual(banner_count, len(thinkbaby.CHAT_BANNER_ITEMS))
        self.assertEqual(
            weather_banner_prices,
            {
                "banner-category-5-hurricane": 5000,
                "banner-supercell-thunderstorm": 4500,
                "banner-blizzard-whiteout": 3500,
                "banner-golden-hour-sunshine": 2800,
                "banner-midnight-drizzle": 2000,
            },
        )
        self.assertEqual(
            thinkbaby.CHAT_BANNER_FLAG_CODES,
            ("US", "CA", "GB", "AU", "NZ", "FR", "DE", "IT", "ES", "JP",
             "KR", "CN", "IN", "BR", "MX"),
        )
        self.assertEqual(len(thinkbaby.CHAT_BANNER_FLAG_CODES), 15)
        self.assertIn("Flag", page.get_data(as_text=True))

    def test_removed_country_flags_are_hidden_and_cannot_be_equipped(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            retired_flag_id = database.execute(
                """
                INSERT INTO shop_items
                    (name, emoji, description, cost, is_premium, item_type, style_key)
                VALUES ('AF Flag', '', 'Retired flag', 1000, 0, 'chat_banner', 'flag-af')
                """
            ).lastrowid
            database.commit()

        page = self.client.get("/shop")
        self.assertNotIn(b"AF Flag", page.data)
        response = self.client.post(
            "/api/shop/select",
            json={"item_id": retired_flag_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.get_json()["error"],
            "This cosmetic is not configured correctly.",
        )

    def test_banner_themes_and_reduce_motion_setting_are_available(self):
        settings = self.client.get("/settings")
        self.assertEqual(settings.status_code, 200)
        self.assertIn(b"Reduce Motion (Static Banners)", settings.data)
        self.assertIn(b"thinkbaby_reduce_motion", settings.data)

        styles = self.client.get("/static/thinkbaby-theme.css")
        self.assertEqual(styles.status_code, 200)
        for banner in (
            "banner-bikini-bubbles",
            "banner-jellyfish-fields",
            "banner-pineapple-gold",
            "banner-mountain-town",
            "banner-bus-stop",
            "banner-orange-parka",
            "banner-christmas-aurora",
            "banner-festive-lights",
            "banner-candy-cane",
            "banner-category-5-hurricane",
            "banner-supercell-thunderstorm",
            "banner-blizzard-whiteout",
            "banner-golden-hour-sunshine",
            "banner-midnight-drizzle",
        ):
            self.assertIn(b"chat-banner-" + banner.encode(), styles.data)
        self.assertIn(b".weather-cloud-layer", styles.data)
        self.assertIn(b".weather-banner-canvas", styles.data)
        self.assertIn(b".weather-gpu-canvas", styles.data)
        self.assertIn(b".reduce-motion", styles.data)
        styles.close()

        renderer = self.client.get("/static/weather-banners.js")
        self.assertEqual(renderer.status_code, 200)
        for renderer_feature in (
            "new IntersectionObserver",
            "THREE.WebGLRenderer",
            "hurricaneFragmentShader",
            "VANTA.CLOUDS",
            "VANTA.FOG",
            "createConicGradient",
            "prefers-reduced-motion",
        ):
            self.assertIn(renderer_feature.encode(), renderer.data)
        renderer.close()
        for page_path in ("/", "/shop"):
            page = self.client.get(page_path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"weather-banners.js", page.data)
            page.close()

        for artwork in (
            "christmas-presents.svg",
            "christmas-tree.svg",
            "bikini-bubbles.svg",
            "jellyfish-fields.svg",
            "golden-pineapple.svg",
            "quiet-mountain-town.svg",
            "winter-bus-stop.svg",
            "orange-parka.svg",
            "north-pole-aurora.svg",
            "festive-lights.svg",
            "peppermint-shimmer.svg",
        ):
            response = self.client.get(f"/static/banners/{artwork}")
            self.assertEqual(response.status_code, 200, artwork)
            self.assertIn(b"<svg", response.data, artwork)
            self.assertEqual(
                ElementTree.fromstring(response.data).tag,
                "{http://www.w3.org/2000/svg}svg",
                artwork,
            )
            response.close()

    def test_christmas_tag_rename_migration_updates_equipped_tag(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE shop_items SET name = 'Christmas: Snowflake' "
                "WHERE item_type = 'tag' AND name = 'Snowflake'"
            )
            database.execute(
                "UPDATE users SET custom_tag = 'Christmas: Snowflake' "
                "WHERE id = ?",
                (self.owner_id,),
            )
            database.execute(
                "DELETE FROM app_migrations WHERE name = 'christmas_tag_names_v1'"
            )
            database.commit()
            thinkbaby.init_db()
            item_name = database.execute(
                "SELECT name FROM shop_items WHERE item_type = 'tag' "
                "AND name = 'Snowflake'"
            ).fetchone()["name"]
            equipped_tag = database.execute(
                "SELECT custom_tag FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["custom_tag"]
            old_names = database.execute(
                "SELECT COUNT(*) FROM shop_items WHERE name LIKE 'Christmas: %'"
            ).fetchone()[0]
        self.assertEqual(item_name, "Snowflake")
        self.assertEqual(equipped_tag, "Snowflake")
        self.assertEqual(old_names, 0)

    def test_christmas_name_color_is_1000_coins_and_chat_banners_only_affect_presence(self):
        member_client = self.create_member_client()
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET coins = 1000 WHERE id = ?", (self.member_id,)
            )
            name_color_id = database.execute(
                "SELECT id FROM shop_items WHERE item_type = 'name_gradient' "
                "AND style_key = 'christmas'"
            ).fetchone()["id"]
            banner_id = database.execute(
                "SELECT id FROM shop_items WHERE item_type = 'chat_banner' "
                "AND style_key = 'christmas-tree'"
            ).fetchone()["id"]
            database.commit()

        name_color = member_client.post(
            "/api/shop/select",
            json={"item_id": name_color_id},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(name_color.status_code, 200)
        self.assertEqual(name_color.get_json()["coins"], 0)
        self.assertEqual(name_color.get_json()["style_key"], "christmas")
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET coins = 1000 WHERE id = ?", (self.member_id,)
            )
            database.commit()
        banner = member_client.post(
            "/api/shop/select",
            json={"item_id": banner_id},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(banner.status_code, 200)
        presence = member_client.get("/api/presence").get_json()["users"]
        member = next(item for item in presence if item["id"] == self.member_id)
        self.assertEqual(member["chat_banner"], "christmas-tree")
        self.assertNotIn(
            b"christmas-tree", member_client.get("/members/MemberOne").data
        )
        self.assertIn(b"chatBannerEmojis", self.client.get("/").data)
        self.assertIn(b"chatBannerStyles", self.client.get("/").data)
        self.assertEqual(
            member_client.post(
                "/api/shop/unequip",
                json={"item_type": "chat_banner"},
                headers={"X-CSRF-Token": "member-csrf-token"},
            ).status_code,
            200,
        )
        member = next(
            item
            for item in member_client.get("/api/presence").get_json()["users"]
            if item["id"] == self.member_id
        )
        self.assertEqual(member["chat_banner"], "")

    def test_homepage_has_no_duplicate_top_navigation_or_browse_together_copy(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b"Browse together", page.data)
        self.assertNotIn(b"Browse Together", page.data)
        self.assertNotIn(b'class="site-tabs"', page.data)
        self.assertIn(b"Profile customization", page.data)

    def test_legacy_profile_uploads_copy_without_overwriting_existing_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            legacy_uploads = os.path.join(temp_dir, "legacy", "uploads")
            persistent_uploads = os.path.join(temp_dir, "persistent", "uploads")
            os.makedirs(legacy_uploads)
            os.makedirs(persistent_uploads)
            with open(os.path.join(legacy_uploads, "avatar.png"), "wb") as file:
                file.write(b"saved avatar")
            with open(os.path.join(legacy_uploads, "banner.png"), "wb") as file:
                file.write(b"old banner")
            with open(os.path.join(persistent_uploads, "banner.png"), "wb") as file:
                file.write(b"persistent banner")

            thinkbaby.preserve_legacy_uploads(legacy_uploads, persistent_uploads)

            with open(os.path.join(persistent_uploads, "avatar.png"), "rb") as file:
                copied_avatar = file.read()
            with open(os.path.join(persistent_uploads, "banner.png"), "rb") as file:
                existing_banner = file.read()
        self.assertEqual(copied_avatar, b"saved avatar")
        self.assertEqual(existing_banner, b"persistent banner")

    def test_new_registrations_start_with_1000_coins(self):
        client = self.create_anonymous_client()
        response = client.post(
            "/register",
            data={
                "csrf_token": "register-csrf-token",
                "username": "NewMember",
                "password": "a-long-enough-password",
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        with thinkbaby.app.app_context():
            account = thinkbaby.get_db().execute(
                "SELECT coins, xp, chess_elo, checkers_elo FROM users "
                "WHERE username = 'NewMember'"
            ).fetchone()
        self.assertEqual(tuple(account), (1000, 0, 500, 500))

    def test_existing_messages_and_game_wins_seed_stats_once(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            channel_id = database.execute(
                "SELECT id FROM channels WHERE slug = 'general'"
            ).fetchone()["id"]
            database.executemany(
                "INSERT INTO messages (user_id, channel_id, content) VALUES (?, ?, ?)",
                [
                    (self.member_id, channel_id, "legacy message one"),
                    (self.member_id, channel_id, "legacy message two"),
                ],
            )
            database.execute(
                "INSERT INTO game_challenges "
                "(challenger_id, challenged_id, game, status, winner_id) "
                "VALUES (?, ?, 'chess', 'completed', ?)",
                (self.owner_id, self.member_id, self.member_id),
            )
            database.execute(
                "DELETE FROM app_migrations "
                "WHERE name = 'game_and_xp_stats_backfill_v1'"
            )
            database.commit()

            thinkbaby.init_db()
            member = database.execute(
                "SELECT chess_wins, checkers_wins, xp FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
            thinkbaby.init_db()
            later_xp = database.execute(
                "SELECT xp FROM users WHERE id = ?", (self.member_id,)
            ).fetchone()["xp"]

        self.assertEqual(tuple(member), (1, 0, 70))
        self.assertEqual(later_xp, 70)

    def test_configured_owners_receive_10000_coins_once(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            tungtung_id = database.execute(
                "INSERT INTO users (username, password_hash, role, coins) "
                "VALUES (?, ?, 'Owner', 18)",
                ("TungTung", generate_password_hash("test-password")),
            ).lastrowid
            database.execute(
                "UPDATE users SET coins = 12 WHERE id = ?", (self.owner_id,)
            )
            database.execute(
                "UPDATE users SET coins = 22 WHERE id = ?", (self.member_id,)
            )
            database.execute(
                "DELETE FROM app_migrations "
                "WHERE name = 'configured_owners_coin_balance_10000_v1'"
            )
            database.commit()

            thinkbaby.init_db()
            first_balances = database.execute(
                "SELECT id, coins FROM users WHERE id IN (?, ?, ?)",
                (self.owner_id, tungtung_id, self.member_id),
            ).fetchall()
            database.execute(
                "UPDATE users SET coins = 12000 WHERE id = ?", (self.owner_id,)
            )
            database.execute(
                "UPDATE users SET coins = 13000 WHERE id = ?", (tungtung_id,)
            )
            database.commit()
            thinkbaby.init_db()
            later_balances = database.execute(
                "SELECT id, coins FROM users WHERE id IN (?, ?, ?)",
                (self.owner_id, tungtung_id, self.member_id),
            ).fetchall()

        self.assertEqual(
            {row["id"]: row["coins"] for row in first_balances},
            {self.owner_id: 10000, tungtung_id: 10000, self.member_id: 22},
        )
        self.assertEqual(
            {row["id"]: row["coins"] for row in later_balances},
            {self.owner_id: 12000, tungtung_id: 13000, self.member_id: 22},
        )

    def test_mentions_are_detected_and_message_xp_is_awarded(self):
        sent = self.client.post(
            "/api/messages",
            json={"content": "Hello @MemberOne"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        email = self.client.post(
            "/api/messages",
            json={"content": "Email owner@MemberOne"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(email.status_code, 201)
        member = self.create_member_client()
        messages = member.get("/api/messages?channel=general").get_json()["messages"]
        mention = next(
            message for message in messages
            if message["id"] == sent.get_json()["message"]["id"]
        )
        email_only = next(
            message for message in messages
            if message["id"] == email.get_json()["message"]["id"]
        )
        self.assertEqual(mention["mentions"], ["MemberOne"])
        self.assertTrue(mention["mentioned_current_user"])
        self.assertEqual(email_only["mentions"], [])
        self.assertFalse(email_only["mentioned_current_user"])
        with thinkbaby.app.app_context():
            owner_xp = thinkbaby.get_db().execute(
                "SELECT xp FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["xp"]
        self.assertEqual(owner_xp, 20)

    def test_admin_soundboard_is_channel_scoped_and_restricted(self):
        member = self.create_member_client()
        denied = member.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "bass_drop"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        played = self.client.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "bass_drop"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        mp3_played = self.client.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "la_peace"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        events = member.get("/api/soundboard?channel=general&after=0")
        other_channel_events = member.get("/api/soundboard?channel=ideas&after=0")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(played.status_code, 201)
        self.assertEqual(mp3_played.status_code, 201)
        self.assertEqual(events.status_code, 200)
        self.assertEqual(events.get_json()["events"][0]["sound_key"], "bass_drop")
        self.assertEqual(other_channel_events.get_json()["events"], [])
        invalid = self.client.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "unknown"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn(b"Sound is required", member.get("/").data)
        self.assertIn(b"Enable audio and continue", member.get("/").data)
        self.assertNotIn(b"Admin meme soundboard", member.get("/").data)
        self.assertIn(b"Admin meme soundboard", self.client.get("/").data)

    def test_soundboard_cooldown_is_global_and_titus_is_exempt(self):
        with thinkbaby.app.app_context():
            admin_id = thinkbaby.get_db().execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("AdminOne", generate_password_hash("test-password"), "Admin"),
            ).lastrowid
            thinkbaby.get_db().commit()
        admin = thinkbaby.app.test_client()
        with admin.session_transaction() as session:
            session["user_id"] = admin_id
            session["_csrf_token"] = "admin-csrf-token"

        first_sound = admin.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "bass_drop"},
            headers={"X-CSRF-Token": "admin-csrf-token"},
        )
        titus_sound = self.client.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "tiny_victory"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        blocked_sound = admin.post(
            "/api/soundboard",
            json={"channel": "ideas", "sound_key": "record_skip"},
            headers={"X-CSRF-Token": "admin-csrf-token"},
        )
        self.assertEqual(first_sound.status_code, 201)
        self.assertEqual(titus_sound.status_code, 201)
        self.assertEqual(blocked_sound.status_code, 429)
        self.assertGreater(blocked_sound.get_json()["retry_after"], 0)

        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE soundboard_events SET created_at = "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-61 seconds') "
                "WHERE id = (SELECT MAX(id) FROM soundboard_events)"
            )
            thinkbaby.get_db().commit()
        after_cooldown = admin.post(
            "/api/soundboard",
            json={"channel": "ideas", "sound_key": "record_skip"},
            headers={"X-CSRF-Token": "admin-csrf-token"},
        )
        self.assertEqual(after_cooldown.status_code, 201)

    def test_soundboard_migration_preserves_old_events_and_accepts_mp3_keys(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            channel_id = database.execute(
                "SELECT id FROM channels WHERE slug = 'general'"
            ).fetchone()["id"]
            original_event_id = database.execute(
                "INSERT INTO soundboard_events (channel_id, user_id, sound_key) "
                "VALUES (?, ?, 'bass_drop')",
                (channel_id, self.owner_id),
            ).lastrowid
            database.commit()
            database.execute("DROP INDEX IF EXISTS soundboard_channel_event_idx")
            database.execute(
                "ALTER TABLE soundboard_events RENAME TO soundboard_events_current"
            )
            database.execute(
                """
                CREATE TABLE soundboard_events (
                    id INTEGER PRIMARY KEY,
                    channel_id INTEGER NOT NULL REFERENCES channels(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    sound_key TEXT NOT NULL CHECK (sound_key IN
                        ('bass_drop', 'error_wobble', 'tiny_victory', 'record_skip')),
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                )
                """
            )
            database.execute(
                "INSERT INTO soundboard_events "
                "SELECT * FROM soundboard_events_current"
            )
            database.execute("DROP TABLE soundboard_events_current")
            database.execute(
                "DELETE FROM app_migrations WHERE name = 'mp3_soundboard_sounds_v1'"
            )
            database.commit()

            thinkbaby.init_db()

            preserved_event = database.execute(
                "SELECT id, sound_key FROM soundboard_events WHERE id = ?",
                (original_event_id,),
            ).fetchone()
            self.assertEqual(preserved_event["sound_key"], "bass_drop")

        mp3_played = self.client.post(
            "/api/soundboard",
            json={"channel": "general", "sound_key": "la_peace"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(mp3_played.status_code, 201)

    def test_soundboard_mp3_assets_are_available_and_required_gate_is_rendered(self):
        page = self.client.get("/")
        self.assertIn(b'id="audio-gate"', page.data)
        self.assertIn(b"no in-app mute control", page.data)
        for filename in thinkbaby.SOUNDBOARD_AUDIO_FILES.values():
            response = self.client.get(f"/static/{filename}")
            self.assertEqual(response.status_code, 200, filename)
            self.assertEqual(response.mimetype, "audio/mpeg", filename)
            response.close()

    def test_chess_and_checkers_wins_update_separate_ratings_and_leaderboard(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            owner = database.execute(
                "SELECT chess_elo, checkers_elo FROM users WHERE id = ?",
                (self.owner_id,),
            ).fetchone()
            member = database.execute(
                "SELECT chess_elo, checkers_elo FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
            self.assertEqual(tuple(owner), (500, 500))
            self.assertEqual(tuple(member), (500, 500))
            chess_state = {
                "game": "chess",
                "turn": "white",
                "white_id": self.owner_id,
                "black_id": self.member_id,
                "board": [[None for _ in range(8)] for _ in range(8)],
            }
            chess_state["board"][1][0] = "wR"
            chess_state["board"][0][0] = "bK"
            checkers_state = {
                "game": "checkers",
                "turn": "white",
                "white_id": self.owner_id,
                "black_id": self.member_id,
                "board": [[None for _ in range(8)] for _ in range(8)],
            }
            checkers_state["board"][5][0] = "w"
            checkers_state["board"][4][1] = "b"
            chess_id = database.execute(
                "INSERT INTO game_challenges "
                "(challenger_id, challenged_id, game, status, board_state, turn_user_id) "
                "VALUES (?, ?, 'chess', 'active', ?, ?)",
                (
                    self.owner_id,
                    self.member_id,
                    json.dumps(chess_state),
                    self.owner_id,
                ),
            ).lastrowid
            checkers_id = database.execute(
                "INSERT INTO game_challenges "
                "(challenger_id, challenged_id, game, status, board_state, turn_user_id) "
                "VALUES (?, ?, 'checkers', 'active', ?, ?)",
                (
                    self.owner_id,
                    self.member_id,
                    json.dumps(checkers_state),
                    self.owner_id,
                ),
            ).lastrowid
            database.commit()

        chess_win = self.client.post(
            f"/api/games/challenges/{chess_id}/move",
            json={"from_row": 1, "from_col": 0, "to_row": 0, "to_col": 0},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        checkers_win = self.client.post(
            f"/api/games/challenges/{checkers_id}/move",
            json={"from_row": 5, "from_col": 0, "to_row": 3, "to_col": 2},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(chess_win.status_code, 200)
        self.assertEqual(checkers_win.status_code, 200)
        with thinkbaby.app.app_context():
            owner = thinkbaby.get_db().execute(
                "SELECT chess_wins, chess_elo, checkers_wins, checkers_elo, xp "
                "FROM users WHERE id = ?",
                (self.owner_id,),
            ).fetchone()
            member = thinkbaby.get_db().execute(
                "SELECT chess_elo, checkers_elo FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
        self.assertEqual(tuple(owner), (1, 516, 1, 516, 100))
        self.assertEqual(tuple(member), (484, 484))
        self.assertEqual(thinkbaby.level_for_xp(99), 1)
        self.assertEqual(thinkbaby.level_for_xp(100), 2)
        self.assertEqual(thinkbaby.level_for_xp(300), 3)
        leaderboard = self.client.get("/leaderboard")
        self.assertEqual(leaderboard.status_code, 200)
        self.assertIn(b"Chess ELO", leaderboard.data)
        self.assertIn(b"Checkers wins", leaderboard.data)
        self.assertIn(b"Messages sent", leaderboard.data)

    def test_owner_can_update_member_role(self):
        response = self.client.post(
            "/api/roles",
            json={"username": "MemberOne", "role": "Moderator"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["role"], "Moderator")

    def test_initial_staff_role_reset_migration_runs_only_once(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            admin_id = database.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("ExistingAdmin", generate_password_hash("test-password"), "Admin"),
            ).lastrowid
            trial_id = database.execute(
                """
                INSERT INTO users
                    (username, password_hash, role, trial_mod_until)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "ExistingTrialMod",
                    generate_password_hash("test-password"),
                    "Trial Mod",
                    "2099-01-01T00:00:00+00:00",
                ),
            ).lastrowid
            database.execute(
                "DELETE FROM app_migrations WHERE name = 'initial_staff_role_reset_v1'"
            )
            database.commit()

            thinkbaby.init_db()
            reset_roles = database.execute(
                "SELECT id, role, trial_mod_until FROM users WHERE id IN (?, ?)",
                (admin_id, trial_id),
            ).fetchall()
            self.assertEqual({row["role"] for row in reset_roles}, {"Member"})
            self.assertTrue(all(row["trial_mod_until"] is None for row in reset_roles))

            database.execute(
                "UPDATE users SET role = 'Moderator' WHERE id = ?", (admin_id,)
            )
            database.commit()
            thinkbaby.init_db()
            self.assertEqual(
                database.execute(
                    "SELECT role FROM users WHERE id = ?", (admin_id,)
                ).fetchone()["role"],
                "Moderator",
            )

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

    def test_ban_with_reason_is_announced_in_general_chat(self):
        response = self.client.post(
            "/api/commands",
            json={"command": "/ban MemberOne Repeated spam"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        messages = self.client.get("/api/messages?channel=general").get_json()["messages"]
        self.assertIn("banned MemberOne: Repeated spam", messages[-1]["content"])

    def test_owner_slash_role_command_can_assign_owner_and_timed_trial_roles(self):
        promoted = self.client.post(
            "/api/commands",
            json={"command": "/role MemberOne Owner"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(promoted.status_code, 200)
        demoted = self.client.post(
            "/api/commands",
            json={"command": "/role MemberOne Trial Mod 3"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(demoted.status_code, 200)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT role, trial_mod_until FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
        self.assertEqual(row["role"], "Trial Mod")
        self.assertIsNotNone(row["trial_mod_until"])

    def test_owner_cannot_demote_themselves_with_role_command(self):
        response = self.client.post(
            "/api/commands",
            json={"command": "/role Titus Admin"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 403)

    def test_role_command_requires_a_trial_duration_between_one_and_seven_days(self):
        for command in (
            "/role MemberOne Trial Mod",
            "/role MemberOne Trial Mod 0",
            "/role MemberOne Trial Mod 8",
        ):
            with self.subTest(command=command):
                response = self.client.post(
                    "/api/commands",
                    json={"command": command},
                    headers={"X-CSRF-Token": "test-csrf-token"},
                )
                self.assertEqual(response.status_code, 400)

    def test_admin_slash_role_command_cannot_assign_owner(self):
        with thinkbaby.app.app_context():
            admin_id = thinkbaby.get_db().execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES ('AdminOne', ?, 'Admin')",
                (generate_password_hash("test-password"),),
            ).lastrowid
            thinkbaby.get_db().commit()
        client = thinkbaby.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = admin_id
            session["_csrf_token"] = "admin-csrf-token"
        response = client.post(
            "/api/commands",
            json={"command": "/role MemberOne Owner"},
            headers={"X-CSRF-Token": "admin-csrf-token"},
        )
        self.assertEqual(response.status_code, 403)

    def test_owner_can_equip_shop_tag(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET coins = 50 WHERE id = ?", (self.owner_id,)
            )
            item_id = database.execute(
                "INSERT INTO shop_items (name, emoji, description) "
                "VALUES ('Cloud', '☁️', 'Calm tag')"
            ).lastrowid
            database.commit()
        response = self.client.post(
            "/api/shop/select",
            json={"item_id": item_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["tag"], "Cloud")
        self.assertFalse(response.get_json()["purchased"])
        self.assertEqual(response.get_json()["coins"], 50)
        equipped = self.client.post(
            "/api/shop/select",
            json={"item_id": item_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(equipped.get_json()["coins"], 50)
        self.assertFalse(equipped.get_json()["purchased"])
        removed = self.client.post(
            "/api/shop/unequip",
            json={"item_type": "tag"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(removed.status_code, 200)
        with thinkbaby.app.app_context():
            tag = thinkbaby.get_db().execute(
                "SELECT custom_tag FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["custom_tag"]
        self.assertEqual(tag, "")

    def test_owner_has_premium_and_all_shop_items_without_spending_coins(self):
        page = self.client.get("/shop")
        self.assertEqual(page.status_code, 200)
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            owner = database.execute(
                "SELECT is_premium FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()
            item_count = database.execute(
                "SELECT COUNT(*) FROM shop_items"
            ).fetchone()[0]
            owned_count = database.execute(
                "SELECT COUNT(*) FROM user_shop_items WHERE user_id = ?",
                (self.owner_id,),
            ).fetchone()[0]
            premium_item_id = database.execute(
                "SELECT id FROM shop_items "
                "WHERE item_type = 'name_gradient' AND style_key = 'ruby'"
            ).fetchone()["id"]
        self.assertEqual(owner["is_premium"], 1)
        self.assertEqual(owned_count, item_count)

        equipped = self.client.post(
            "/api/shop/select",
            json={"item_id": premium_item_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(equipped.status_code, 200)
        self.assertEqual(equipped.get_json()["coins"], 0)
        self.assertEqual(equipped.get_json()["style_key"], "ruby")

    def test_owner_can_equip_profile_cosmetics(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET coins = 10000 WHERE id = ?", (self.owner_id,)
            )
            background_id = database.execute(
                "SELECT id FROM shop_items "
                "WHERE item_type = 'background' AND style_key = 'aurora'"
            ).fetchone()["id"]
            gradient_id = database.execute(
                "SELECT id FROM shop_items "
                "WHERE item_type = 'name_gradient' AND style_key = 'ocean'"
            ).fetchone()["id"]
            database.commit()
        background = self.client.post(
            "/api/shop/select",
            json={"item_id": background_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        gradient = self.client.post(
            "/api/shop/select",
            json={"item_id": gradient_id},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(background.status_code, 200)
        self.assertEqual(gradient.status_code, 200)
        profile = self.client.get("/members/Titus")
        self.assertIn(b"profile-background-aurora", profile.data)
        self.assertIn(b"name-gradient-ocean", profile.data)
        message = self.client.post(
            "/api/messages",
            json={"content": "Gradient name", "channel": "general"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        ).get_json()["message"]
        self.assertEqual(message["name_gradient"], "ocean")
        presence = self.client.get("/api/presence").get_json()["users"]
        owner = next(member for member in presence if member["id"] == self.owner_id)
        self.assertEqual(owner["name_gradient"], "ocean")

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

    def test_white_emoji_background_becomes_transparent(self):
        image_data = io.BytesIO()
        image = Image.new("RGBA", (16, 16), (255, 255, 255, 255))
        for x in range(4, 12):
            for y in range(4, 12):
                image.putpixel((x, y), (250, 40, 100, 255))
        image.save(image_data, format="PNG")
        image_data.seek(0)
        response = self.client.post(
            "/api/emojis",
            data={"name": "clearbg", "emoji": (image_data, "white-background.png")},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        emoji = self.client.get(response.get_json()["url"])
        with Image.open(io.BytesIO(emoji.data)) as result:
            self.assertEqual(result.convert("RGBA").getpixel((0, 0))[3], 0)
            self.assertGreater(result.convert("RGBA").getpixel((8, 8))[3], 0)
        emoji.close()

    def test_animated_gif_keeps_frames_and_transparent_background(self):
        frames = []
        for color in ((250, 40, 100, 255), (40, 160, 250, 255)):
            frame = Image.new("RGBA", (16, 16), (255, 255, 255, 255))
            for x in range(4, 12):
                for y in range(4, 12):
                    frame.putpixel((x, y), color)
            frames.append(frame)
        image_data = io.BytesIO()
        frames[0].save(
            image_data,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=[100, 100],
            loop=0,
            disposal=2,
        )
        image_data.seek(0)
        response = self.client.post(
            "/api/emojis",
            data={"name": "movingbg", "emoji": (image_data, "animated.gif")},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        emoji = self.client.get(response.get_json()["url"])
        with Image.open(io.BytesIO(emoji.data)) as result:
            self.assertEqual(result.n_frames, 2)
            self.assertEqual(result.convert("RGBA").getpixel((0, 0))[3], 0)
        emoji.close()

    def test_existing_emojis_are_migrated_to_transparent_backgrounds(self):
        filename = "legacy-white.png"
        path = os.path.join(self.upload_dir, filename)
        image = Image.new("RGBA", (16, 16), (255, 255, 255, 255))
        image.putpixel((8, 8), (230, 20, 50, 255))
        image.save(path)
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "INSERT INTO custom_emojis (name, filename, created_by) "
                "VALUES ('legacywhite', ?, ?)",
                (filename, self.owner_id),
            )
            database.execute(
                "DELETE FROM app_migrations "
                "WHERE name = 'transparent_custom_emoji_backgrounds'"
            )
            database.commit()
            thinkbaby.init_db()
        with Image.open(path) as migrated:
            self.assertEqual(migrated.convert("RGBA").getpixel((0, 0))[3], 0)
            self.assertEqual(migrated.convert("RGBA").getpixel((8, 8))[3], 255)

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

    def test_mod_rules_channel_is_staff_only_and_read_only_except_owner(self):
        member = self.create_member_client()
        self.assertEqual(member.get("/?channel=mod-rules").status_code, 404)
        self.assertEqual(
            member.get("/api/messages?channel=mod-rules").status_code, 404
        )
        with thinkbaby.app.app_context():
            moderator_id = thinkbaby.get_db().execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES ('ModRulesOne', ?, 'Moderator')",
                (generate_password_hash("test-password"),),
            ).lastrowid
            thinkbaby.get_db().commit()
        moderator = thinkbaby.app.test_client()
        with moderator.session_transaction() as session:
            session["user_id"] = moderator_id
            session["_csrf_token"] = "mod-rules-csrf-token"
        self.assertEqual(moderator.get("/?channel=mod-rules").status_code, 200)
        seeded_rules = moderator.get("/api/messages?channel=mod-rules").get_json()[
            "messages"
        ]
        self.assertGreaterEqual(len(seeded_rules), 7)
        self.assertTrue(any("Be impartial" in message["content"] for message in seeded_rules))
        self.assertEqual(
            moderator.post(
                "/api/messages",
                json={"content": "Staff note", "channel": "mod-rules"},
                headers={"X-CSRF-Token": "mod-rules-csrf-token"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/messages",
                json={"content": "Moderator guidelines", "channel": "mod-rules"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            ).status_code,
            201,
        )

    def test_introductions_channel_is_renamed_in_place_to_updates(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute("DELETE FROM channels WHERE slug = 'updates'")
            introductions_id = database.execute(
                "INSERT INTO channels (slug, name, topic) "
                "VALUES ('introductions', 'Introductions', 'Say hello.')"
            ).lastrowid
            database.execute(
                "DELETE FROM app_migrations "
                "WHERE name = 'introductions_to_updates_v1'"
            )
            database.commit()
            thinkbaby.init_db()
            channel = database.execute(
                "SELECT id, name, read_only FROM channels WHERE slug = 'updates'"
            ).fetchone()
        self.assertEqual(channel["id"], introductions_id)
        self.assertEqual(channel["name"], "Updates")
        self.assertEqual(channel["read_only"], 1)

    def test_existing_introductions_messages_migrate_to_read_only_updates(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            updates_id = database.execute(
                "SELECT id FROM channels WHERE slug = 'updates'"
            ).fetchone()["id"]
            introductions_id = database.execute(
                "INSERT INTO channels (slug, name, topic) "
                "VALUES ('introductions', 'Introductions', 'Say hello.')"
            ).lastrowid
            database.execute(
                "INSERT INTO messages (user_id, channel_id, content) "
                "VALUES (?, ?, 'An old introduction')",
                (self.member_id, introductions_id),
            )
            database.execute(
                "DELETE FROM app_migrations "
                "WHERE name = 'introductions_to_updates_v1'"
            )
            database.commit()
            thinkbaby.init_db()
            channel = database.execute(
                "SELECT id, name, read_only FROM channels WHERE slug = 'updates'"
            ).fetchone()
            old_channel = database.execute(
                "SELECT 1 FROM channels WHERE slug = 'introductions'"
            ).fetchone()
            old_message = database.execute(
                "SELECT channel_id FROM messages WHERE content = 'An old introduction'"
            ).fetchone()

        self.assertEqual(channel["id"], updates_id)
        self.assertEqual(channel["name"], "Updates")
        self.assertEqual(channel["read_only"], 1)
        self.assertIsNone(old_channel)
        self.assertEqual(old_message["channel_id"], updates_id)
        self.assertEqual(self.client.get("/?channel=updates").status_code, 200)
        self.assertEqual(self.create_member_client().get("/?channel=introductions").status_code, 404)
        self.assertEqual(
            self.create_member_client().post(
                "/api/messages",
                json={"content": "Member update", "channel": "updates"},
                headers={"X-CSRF-Token": "member-csrf-token"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/messages",
                json={"content": "Official update", "channel": "updates"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            ).status_code,
            201,
        )

    def test_owner_links_channel_and_owner_only_read_only_rules(self):
        member = self.create_member_client()
        self.assertEqual(self.client.get("/?channel=links").status_code, 200)
        self.assertEqual(self.client.get("/api/messages?channel=links").status_code, 200)
        self.assertEqual(member.get("/?channel=links").status_code, 404)
        self.assertEqual(member.get("/api/messages?channel=links").status_code, 404)
        with thinkbaby.app.app_context():
            moderator_id = thinkbaby.get_db().execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES ('ModOne', ?, 'Moderator')",
                (generate_password_hash("test-password"),),
            ).lastrowid
            thinkbaby.get_db().commit()
        moderator = thinkbaby.app.test_client()
        with moderator.session_transaction() as session:
            session["user_id"] = moderator_id
            session["_csrf_token"] = "moderator-csrf-token"
        link_message = self.client.post(
            "/api/messages",
            json={"content": "Owner-only link", "channel": "links"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        ).get_json()["message"]
        self.assertEqual(moderator.get("/?channel=links").status_code, 404)
        self.assertEqual(
            moderator.delete(
                f"/api/messages/{link_message['id']}",
                headers={"X-CSRF-Token": "moderator-csrf-token"},
            ).status_code,
            403,
        )
        self.assertEqual(
            moderator.post(
                "/api/commands",
                json={"command": f"/delete {link_message['id']}"},
                headers={"X-CSRF-Token": "moderator-csrf-token"},
            ).status_code,
            403,
        )
        self.assertEqual(member.get("/?channel=rules").status_code, 200)
        sent = self.client.post(
            "/api/messages",
            json={"content": "Be kind", "channel": "rules"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(sent.status_code, 201)
        denied = member.post(
            "/api/messages",
            json={"content": "Not allowed", "channel": "rules"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(denied.status_code, 403)
        removed = member.delete(
            f"/api/messages/{sent.get_json()['message']['id']}",
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(removed.status_code, 403)

    def test_message_reward_is_five_coins_once_per_minute(self):
        def send(content):
            return self.client.post(
                "/api/messages",
                json={"content": content},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )

        first = send("First message").get_json()
        second = send("Second message").get_json()
        self.assertEqual((first["coins_earned"], first["coins"]), (True, 5))
        self.assertEqual((second["coins_earned"], second["coins"]), (False, 5))
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE users SET last_coin_reward_at = '2000-01-01T00:00:00Z' "
                "WHERE id = ?",
                (self.owner_id,),
            )
            thinkbaby.get_db().commit()
        third = send("Third message").get_json()
        self.assertEqual((third["coins_earned"], third["coins"]), (True, 10))

    def test_messages_can_reply_only_within_their_channel(self):
        original = self.client.post(
            "/api/messages",
            json={"content": "Original message"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        ).get_json()["message"]
        response = self.client.post(
            "/api/messages",
            json={"content": "A reply", "reply_to_id": original["id"]},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201)
        messages = self.client.get("/api/messages").get_json()["messages"]
        self.assertEqual(messages[-1]["reply_to"]["content"], "Original message")
        invalid = self.client.post(
            "/api/messages",
            json={"content": "Bad reply", "reply_to_id": 9999},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_casino_slots_use_coins_and_return_winnings(self):
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE users SET coins = 10 WHERE id = ?", (self.owner_id,)
            )
            thinkbaby.get_db().commit()
        with patch.object(thinkbaby.secrets, "choice", return_value="🍒"):
            response = self.client.post(
                "/api/casino/play",
                json={"game": "slots", "wager": 2},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["result"]["payout"], 8)
        self.assertEqual(response.get_json()["result"]["coins"], 16)

    def test_casino_pair_and_coin_flip_payouts_are_below_even_money(self):
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE users SET coins = 10 WHERE id = ?", (self.owner_id,)
            )
            thinkbaby.get_db().commit()
        with patch.object(thinkbaby.secrets, "choice", side_effect=["🍒", "🍒", "🍋"]):
            pair = self.client.post(
                "/api/casino/play",
                json={"game": "slots", "wager": 2},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(pair.get_json()["result"]["payout"], 2)
        with patch.object(thinkbaby.secrets, "choice", return_value="heads"):
            coin_flip = self.client.post(
                "/api/casino/play",
                json={"game": "coinflip", "wager": 5, "choice": "heads"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(coin_flip.get_json()["result"]["payout"], 9)

    def test_audio_consent_is_saved_to_the_account(self):
        response = self.client.post(
            "/api/audio-consent", headers={"X-CSRF-Token": "test-csrf-token"}
        )
        self.assertEqual(response.status_code, 200)
        page = self.client.get("/")
        self.assertIn(b'id="audio-gate"', page.data)
        self.assertIn(b'id="audio-gate" role="dialog" aria-modal="true" aria-labelledby="audio-gate-title" hidden', page.data)
        with thinkbaby.app.app_context():
            saved = thinkbaby.get_db().execute(
                "SELECT audio_consent_at FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()["audio_consent_at"]
        self.assertIsNotNone(saved)

    def test_premium_name_colors_are_locked_until_premium_is_active(self):
        member_client = self.create_member_client()
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            item_id = database.execute(
                "SELECT id FROM shop_items "
                "WHERE item_type = 'name_gradient' AND style_key = 'ruby'"
            ).fetchone()["id"]
        denied = member_client.post(
            "/api/shop/select",
            json={"item_id": item_id},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(denied.status_code, 403)
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE users SET is_premium = 1 WHERE id = ?", (self.member_id,)
            )
            thinkbaby.get_db().commit()
        allowed = member_client.post(
            "/api/shop/select",
            json={"item_id": item_id},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.get_json()["style_key"], "ruby")

    def test_owner_sets_tag_color_and_members_cannot_change_it(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            item_id = database.execute(
                "SELECT id FROM shop_items WHERE name = 'He / Him' AND item_type = 'tag'"
            ).fetchone()["id"]
        changed = self.client.patch(
            f"/api/shop/items/{item_id}",
            json={"tag_color": "#123abc"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(changed.status_code, 200)
        member = self.create_member_client()
        denied = member.patch(
            f"/api/shop/items/{item_id}",
            json={"tag_color": "#ffffff"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(denied.status_code, 403)

    def test_profile_customization_exposes_fonts_and_locks_premium_controls(self):
        page = self.create_member_client().get("/profile")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'value="bubble"', page.data)
        self.assertIn(b'value="bold"', page.data)
        self.assertIn(b"Custom join message", page.data)
        self.assertIn(b"Profile song", page.data)
        self.assertNotIn(b'name="join_message"', page.data)
        self.assertNotIn(b'name="profile_song"', page.data)

    def test_blackjack_can_be_played_to_completion(self):
        with thinkbaby.app.app_context():
            thinkbaby.get_db().execute(
                "UPDATE users SET coins = 10 WHERE id = ?", (self.owner_id,)
            )
            thinkbaby.get_db().commit()

        class FixedRandom:
            def shuffle(self, deck):
                deck[:] = deck[:-7] + [
                    "8S", "7S", "6S", "5S", "4S", "3S", "2S"
                ]

        with patch.object(
            thinkbaby.secrets, "SystemRandom", return_value=FixedRandom()
        ):
            start = self.client.post(
                "/api/casino/blackjack",
                json={"wager": 2},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
            self.assertEqual(start.status_code, 201)
            hand_id = start.get_json()["hand"]["id"]
            hit = self.client.post(
                f"/api/casino/blackjack/{hand_id}",
                json={"action": "hit"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
            self.assertEqual(hit.status_code, 200)
            stand = self.client.post(
                f"/api/casino/blackjack/{hand_id}",
                json={"action": "stand"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(stand.status_code, 200)
        self.assertEqual(stand.get_json()["coins"], 12)

    def test_chess_challenge_requires_acceptance_and_alternating_turns(self):
        challenge = self.client.post(
            "/api/games/challenges",
            json={"user_id": self.member_id, "game": "chess"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(challenge.status_code, 201)
        challenge_id = challenge.get_json()["challenge"]["id"]
        member = self.create_member_client()
        accepted = member.post(
            f"/api/games/challenges/{challenge_id}/respond",
            json={"accept": True},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(accepted.status_code, 200)
        move = self.client.post(
            f"/api/games/challenges/{challenge_id}/move",
            json={"from_row": 6, "from_col": 4, "to_row": 4, "to_col": 4},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(move.status_code, 200)
        self.assertEqual(move.get_json()["challenge"]["turn_user_id"], self.member_id)
        wrong_turn = self.client.post(
            f"/api/games/challenges/{challenge_id}/move",
            json={"from_row": 7, "from_col": 6, "to_row": 5, "to_col": 5},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(wrong_turn.status_code, 403)

    def test_casino_and_board_game_pages_render(self):
        casino = self.client.get("/casino")
        games = self.client.get("/games")
        shop = self.client.get("/shop")
        self.assertEqual(casino.status_code, 200)
        self.assertIn(b"Blackjack", casino.data)
        self.assertEqual(games.status_code, 200)
        self.assertIn(b"Chess", games.data)
        self.assertEqual(shop.status_code, 200)
        self.assertIn(b"2000 coins", shop.data)

    def test_moderation_rules_are_public_and_staff_applications_require_login(self):
        rules = thinkbaby.app.test_client().get("/moderation-rules/")
        anonymous_application = thinkbaby.app.test_client().get(
            "/staff-applications/"
        )
        member_application = self.create_member_client().get("/staff-applications/")

        self.assertEqual(rules.status_code, 200)
        self.assertIn(b"Protect privacy", rules.data)
        self.assertEqual(anonymous_application.status_code, 302)
        self.assertIn("/login", anonymous_application.location)
        self.assertEqual(member_application.status_code, 200)
        self.assertIn(b"Why do you think you should be staff?", member_application.data)
        self.assertIn(b"Temporary moderator", member_application.data)

    def test_staff_application_is_private_and_owner_can_assign_trial_role(self):
        member = self.create_member_client()
        answers = {
            "csrf_token": "member-csrf-token",
            "requested_role": "Moderator",
            "motivation": "I want to help members feel safe and welcome here.",
            "scenario_one": "I would stop the harassment, document what happened, and escalate serious threats.",
            "scenario_two": "I would apply the same rules to my friend and explain the action calmly.",
            "scenario_three": "I would review the context from both sides before taking a fair, proportionate action.",
        }
        submitted = member.post("/staff-applications/", data=answers)
        self.assertEqual(submitted.status_code, 302)

        owner_page = self.client.get("/staff-applications/")
        self.assertEqual(owner_page.status_code, 200)
        self.assertIn(b"help members feel safe and welcome", owner_page.data)
        owner_home = self.client.get("/")
        self.assertIn(b'class="site-tab-count">1</span>', owner_home.data)

        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            application_id = database.execute(
                "SELECT id FROM staff_applications WHERE applicant_id = ?",
                (self.member_id,),
            ).fetchone()["id"]
            second_owner_id = database.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("TungTung", generate_password_hash("test-password"), "Owner"),
            ).lastrowid
            database.commit()

        second_owner = thinkbaby.app.test_client()
        with second_owner.session_transaction() as session:
            session["user_id"] = second_owner_id
            session["_csrf_token"] = "second-owner-csrf"
        private_page = second_owner.get("/staff-applications/")
        second_owner_home = second_owner.get("/")
        denied_review = second_owner.post(
            f"/staff-applications/{application_id}/review",
            data={
                "csrf_token": "second-owner-csrf",
                "decision": "approve",
                "role": "Admin",
            },
        )
        self.assertNotIn(b"help members feel safe and welcome", private_page.data)
        self.assertNotIn(b'site-tab-count">1</span>', second_owner_home.data)
        self.assertEqual(denied_review.status_code, 403)

        approved = self.client.post(
            f"/staff-applications/{application_id}/review",
            data={
                "csrf_token": "test-csrf-token",
                "decision": "approve",
                "role": "Trial Mod",
                "trial_days": "3",
            },
        )
        self.assertEqual(approved.status_code, 302)
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            user = database.execute(
                "SELECT role, trial_mod_until FROM users WHERE id = ?",
                (self.member_id,),
            ).fetchone()
            application = database.execute(
                "SELECT status, assigned_role, trial_days, reviewed_by "
                "FROM staff_applications WHERE id = ?",
                (application_id,),
            ).fetchone()
        self.assertEqual(user["role"], "Trial Mod")
        self.assertIsNotNone(user["trial_mod_until"])
        self.assertEqual(application["status"], "approved")
        self.assertEqual(application["assigned_role"], "Trial Mod")
        self.assertEqual(application["trial_days"], 3)
        self.assertEqual(application["reviewed_by"], self.owner_id)

    def test_staff_application_rejects_short_answers_and_duplicate_pending_forms(self):
        member = self.create_member_client()
        invalid = member.post(
            "/staff-applications/",
            data={
                "csrf_token": "member-csrf-token",
                "requested_role": "Admin",
                "motivation": "Too short",
                "scenario_one": "Too short",
                "scenario_two": "Too short",
                "scenario_three": "Too short",
            },
        )
        self.assertEqual(invalid.status_code, 302)
        with thinkbaby.app.app_context():
            count = thinkbaby.get_db().execute(
                "SELECT COUNT(*) AS count FROM staff_applications"
            ).fetchone()["count"]
        self.assertEqual(count, 0)

        valid_answers = {
            "csrf_token": "member-csrf-token",
            "requested_role": "Moderator",
            "motivation": "I want to help members feel safe and welcome here.",
            "scenario_one": "I would stop the harassment and ask an admin for help if needed.",
            "scenario_two": "I would apply the rules consistently even when the member is my friend.",
            "scenario_three": "I would review the context from both sides before deciding what action is fair.",
        }
        first = member.post("/staff-applications/", data=valid_answers)
        duplicate = member.post("/staff-applications/", data=valid_answers)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(duplicate.status_code, 302)
        with thinkbaby.app.app_context():
            count = thinkbaby.get_db().execute(
                "SELECT COUNT(*) AS count FROM staff_applications"
            ).fetchone()["count"]
        self.assertEqual(count, 1)

    def test_premium_page_explains_checkout_is_not_configured(self):
        member = self.create_member_client()
        with patch.object(thinkbaby.stripe, "api_key", None), patch.object(
            thinkbaby, "STRIPE_PRICE_ID", None
        ):
            response = member.get("/premium/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Custom join message", response.data)
        self.assertIn(b"Checkout is coming soon", response.data)
        self.assertIn(b"Continue to secure checkout", response.data)
        self.assertIn(b"Coming Soon</button>", response.data)
        self.assertIn(b'disabled>Continue to secure checkout', response.data)
        self.assertNotIn(b'action="/premium/checkout"', response.data)

        with patch.object(thinkbaby.stripe, "api_key", "sk_test_placeholder"):
            with patch.object(
                thinkbaby, "STRIPE_PRICE_ID", "price_test_placeholder"
            ):
                configured = member.get("/premium/")
        self.assertIn(b"Continue to secure checkout", configured.data)
        self.assertIn(b'action="/premium/checkout"', configured.data)

    def test_chat_navigation_and_browser_controls_render(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Apps &amp; Proxy", response.data)
        self.assertIn(b"Account &amp; Admin", response.data)
        self.assertIn(b'id="staff-search"', response.data)
        self.assertIn(b'id="staff-role-filter"', response.data)

        browser = self.client.get("/web-browser/")
        self.assertEqual(browser.status_code, 200)
        self.assertIn(b'id="browser-fullscreen"', browser.data)
        self.assertIn(b"Search or enter a URL", browser.data)

    def test_web_browser_requires_login_and_uses_configured_wisp(self):
        anonymous = thinkbaby.app.test_client()
        response = anonymous.get("/web-browser/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

        original_wisp_url = thinkbaby.app.config["SCRAMJET_WISP_URL"]
        thinkbaby.app.config["SCRAMJET_WISP_URL"] = "wss://wisp.example/wisp/"
        try:
            page = self.client.get("/web-browser/")
        finally:
            thinkbaby.app.config["SCRAMJET_WISP_URL"] = original_wisp_url

        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Web browser", page.data)
        self.assertIn(b">Games</a>", page.data)
        self.assertIn(b"wss://wisp.example/wisp/", page.data)
        self.assertIn(
            "connect-src 'self' data: wss://wisp.example",
            page.headers["Content-Security-Policy"],
        )
        self.assertIn(
            "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'",
            page.headers["Content-Security-Policy"],
        )

    def test_gn_math_catalog_disables_unverified_and_missing_sources(self):
        source = """
        const GAME_DATA=[
          {"name":"Direct Game","categoryName":"Arcade","src":"https://atarisalon.com/games/direct.html"},
          {"name":"Framed Game","categoryName":"Arcade","src":"https://www.crazygames.com/game/example"},
          {"name":"No Source","categoryName":"Puzzle"},
          {"name":"Unknown Host","categoryName":"Other","src":"https://unverified.example/game.html"},
          {"name":"Insecure Source","categoryName":"Other","src":"http://atarisalon.com/game.html"}
        ];
        """
        catalog = thinkbaby._normalize_gn_math_catalog(source)
        self.assertEqual(len(catalog), 5)
        self.assertTrue(catalog[0]["embeddable"])
        self.assertEqual(
            catalog[0]["src"], "https://atarisalon.com/games/direct.html"
        )
        self.assertFalse(catalog[1]["embeddable"])
        self.assertIn("restricts iframe", catalog[1]["unavailable_reason"])
        self.assertFalse(catalog[2]["embeddable"])
        self.assertIn("does not provide", catalog[2]["unavailable_reason"])
        self.assertFalse(catalog[3]["embeddable"])
        self.assertIn("not been verified", catalog[3]["unavailable_reason"])
        self.assertFalse(catalog[4]["embeddable"])

    def test_gn_math_game_library_uses_direct_sources_in_sandboxed_iframe(self):
        anonymous = thinkbaby.app.test_client()
        response = anonymous.get("/game-library/catalog.json")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

        catalog = [
            {
                "title": "Direct Game",
                "category": "Arcade",
                "src": "https://atarisalon.com/games/direct.html",
                "embeddable": True,
                "unavailable_reason": "",
            },
            {
                "title": "Blocked Game",
                "category": "Arcade",
                "src": None,
                "embeddable": False,
                "unavailable_reason": "This source host restricts iframe embedding.",
            },
        ]
        with patch.object(thinkbaby, "get_gn_math_catalog", return_value=catalog):
            page = self.client.get("/browser-games/")
            catalog_response = self.client.get("/game-library/catalog.json")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Games library", page.data)
        self.assertIn(b"sandbox=\"allow-scripts allow-same-origin", page.data)
        self.assertIn(b"gameFrame.src = game.src", page.data)
        self.assertNotIn(b"gameLibraryBaseUrl", page.data)
        self.assertIn(b"Games powered by", page.data)
        self.assertIn(b'target="_blank"', page.data)
        self.assertIn(
            "frame-src 'self' " + " ".join(
                f"https://{host}" for host in thinkbaby.GN_MATH_FRAME_HOSTS
            ),
            page.headers["Content-Security-Policy"],
        )
        self.assertEqual(catalog_response.status_code, 200)
        self.assertEqual(catalog_response.get_json(), catalog)

    def test_gn_math_catalog_failure_returns_a_clear_service_error(self):
        with patch.object(
            thinkbaby, "get_gn_math_catalog", side_effect=ValueError("bad catalog")
        ):
            response = self.client.get("/game-library/catalog.json")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.get_json()["error"],
            "The GN-Math catalog is temporarily unavailable.",
        )

    def test_browser_games_service_worker_has_scoped_uncached_response(self):
        response = self.client.get("/browser-games/sw.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("shouldRoute", response.get_data(as_text=True))
        self.assertEqual(response.headers["Service-Worker-Allowed"], "/browser-games/")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        response.close()

    def test_browser_games_runtime_assets_are_available(self):
        for path in (
            "/static/scramjet/browser-games.js",
            "/static/scramjet/scramjet.js",
            "/static/scramjet/scramjet.wasm",
            "/static/scramjet/controller/controller.api.js",
            "/static/scramjet/controller/controller.inject.js",
            "/static/scramjet/controller/controller.sw.js",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_web_browser_rejects_invalid_wisp_configuration(self):
        original_wisp_url = thinkbaby.app.config["SCRAMJET_WISP_URL"]
        thinkbaby.app.config["SCRAMJET_WISP_URL"] = "https://wisp.example/wisp/"
        try:
            response = self.client.get("/web-browser/")
        finally:
            thinkbaby.app.config["SCRAMJET_WISP_URL"] = original_wisp_url

        self.assertEqual(response.status_code, 503)

    def test_licenses_page_exposes_license_and_source(self):
        page = self.client.get("/licenses")
        license_response = self.client.get("/LICENSE")

        self.assertEqual(page.status_code, 200)
        self.assertIn(b"AGPL-3.0-only", page.data)
        self.assertIn(b"github.com/Titusainda1/Thinkbaby", page.data)
        self.assertEqual(license_response.status_code, 200)
        self.assertIn(b"GNU AFFERO GENERAL PUBLIC LICENSE", license_response.data)
        license_response.close()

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

    def test_premium_join_message_is_saved_and_announced_once_when_online(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET is_premium = 1, last_seen_at = NULL WHERE id = ?",
                (self.owner_id,),
            )
            database.commit()

        settings = self.client.get("/profile")
        self.assertIn(b"Custom join message", settings.data)
        saved = self.client.post(
            "/profile",
            data={
                "bio": "",
                "profile_font": "modern",
                "join_message": "Hello, I just joined!",
                "profile_song": "https://example.com/song.mp3",
                "csrf_token": "test-csrf-token",
            },
        )
        self.assertEqual(saved.status_code, 302)

        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            stored = database.execute(
                "SELECT join_message, profile_song FROM users WHERE id = ?",
                (self.owner_id,),
            ).fetchone()
            database.execute(
                "UPDATE users SET last_seen_at = NULL WHERE id = ?",
                (self.owner_id,),
            )
            database.commit()
        self.assertEqual(stored["join_message"], "Hello, I just joined!")
        self.assertEqual(stored["profile_song"], "https://example.com/song.mp3")

        self.client.get("/api/presence")
        self.client.get("/api/presence")
        with thinkbaby.app.app_context():
            join_count = thinkbaby.get_db().execute(
                "SELECT COUNT(*) FROM messages "
                "WHERE user_id = ? AND content = ?",
                (self.owner_id, "👋 Hello, I just joined!"),
            ).fetchone()[0]
        self.assertEqual(join_count, 1)

    def test_nonpremium_join_message_is_not_announced(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET join_message = ?, last_seen_at = NULL WHERE id = ?",
                ("A premium-only hello", self.member_id),
            )
            database.commit()

        self.create_member_client().get("/api/presence")
        with thinkbaby.app.app_context():
            join_count = thinkbaby.get_db().execute(
                "SELECT COUNT(*) FROM messages "
                "WHERE user_id = ? AND content = ?",
                (self.member_id, "👋 A premium-only hello"),
            ).fetchone()[0]
        self.assertEqual(join_count, 0)

    def test_anonymous_login_page_loads_without_a_user(self):
        response = self.create_anonymous_client().get("/login")
        self.assertEqual(response.status_code, 200)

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
        response = self.client.get("/?channel=updates")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Owner tools", response.data)
        self.assertIn(b'id="command-popup"', response.data)
        self.assertIn(b"/role <username>", response.data)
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
            message_columns = {
                column["name"]
                for column in thinkbaby.get_db().execute("PRAGMA table_info(messages)")
            }
            channel_columns = {
                column["name"]
                for column in thinkbaby.get_db().execute("PRAGMA table_info(channels)")
            }
            shop_columns = {
                column["name"]
                for column in thinkbaby.get_db().execute("PRAGMA table_info(shop_items)")
            }
        self.assertEqual((row["content"], row["slug"]), ("Kept message", "general"))
        self.assertIn("email", user_columns)
        self.assertIn("coins", user_columns)
        self.assertIn("last_coin_reward_at", user_columns)
        self.assertIn("reply_to_id", message_columns)
        self.assertIn("is_owner_only", channel_columns)
        self.assertIn("read_only", channel_columns)
        self.assertIn("profile_background", user_columns)
        self.assertIn("name_gradient", user_columns)
        self.assertIn("cost", shop_columns)
        self.assertIn("item_type", shop_columns)
        self.assertIn("style_key", shop_columns)


    def test_profile_banner_upload_persists_and_falls_back(self):
        member = self.create_member_client()
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 20, 30)).save(buffer, "PNG")
        buffer.seek(0)
        response = member.post(
            "/profile",
            data={
                "csrf_token": "member-csrf-token",
                "bio": "",
                "profile_font": "modern",
                "banner": (buffer, "banner.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT banner_filename FROM users WHERE id = ?", (self.member_id,)
            ).fetchone()
        self.assertTrue(row["banner_filename"])
        served = member.get(f"/uploads/{row['banner_filename']}")
        self.assertEqual(served.status_code, 200)

        bad = io.BytesIO(b"not an image")
        rejected = member.post(
            "/profile",
            data={
                "csrf_token": "member-csrf-token",
                "bio": "",
                "profile_font": "modern",
                "banner": (bad, "banner.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Images must be PNG", rejected.data)

        missing = member.get("/uploads/missing.png")
        self.assertEqual(missing.status_code, 302)
        self.assertTrue(missing.headers["Location"].endswith("thinkbaby.png"))
        self.assertIn("banner-img", member.get("/profile").get_data(as_text=True))

    def test_temporary_ban_is_enforced_and_expires(self):
        from datetime import datetime, timedelta, timezone

        result = self.client.post(
            "/api/commands",
            json={"command": "/ban MemberOne 1h Spamming"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(result.status_code, 200)
        member = self.create_member_client()
        self.assertEqual(member.get("/").status_code, 302)
        self.assertEqual(member.get("/").headers["Location"], "/banned")
        body = member.get("/banned").get_data(as_text=True)
        self.assertIn("THINKBABY account suspended", body)
        self.assertIn("Spamming", body)
        self.assertIn("Temporary", body)
        self.assertEqual(member.get("/api/messages").status_code, 403)

        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET ban_expires_at = ? WHERE id = ?",
                (
                    (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(
                        timespec="seconds"
                    ),
                    self.member_id,
                ),
            )
            database.commit()
        self.assertEqual(self.create_member_client().get("/").status_code, 200)

    def test_permanent_ban_and_unban(self):
        self.client.post(
            "/api/commands",
            json={"command": "/ban MemberOne perm Bad actor"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        member = self.create_member_client()
        self.assertIn("Permanent", member.get("/banned").get_data(as_text=True))
        result = self.client.post(
            "/api/commands",
            json={"command": "/unban MemberOne"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.create_member_client().get("/").status_code, 200)

    def test_ban_requires_a_reason(self):
        result = self.client.post(
            "/api/commands",
            json={"command": "/ban MemberOne"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(result.status_code, 400)

    def test_appeal_flow_and_owner_only_permissions(self):
        self.client.post(
            "/api/commands",
            json={"command": "/ban MemberOne 1d Spam"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        member = self.create_member_client()
        submitted = member.post(
            "/api/appeals",
            json={"appeal": "Please reconsider, I was hacked."},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(submitted.status_code, 200)
        duplicate = member.post(
            "/api/appeals",
            json={"appeal": "This is a duplicate appeal text."},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(duplicate.status_code, 409)

        self.assertEqual(self.client.get("/owner/appeals").status_code, 200)
        self.assertEqual(member.get("/owner/appeals").status_code, 302)
        with thinkbaby.app.app_context():
            appeal_id = thinkbaby.get_db().execute(
                "SELECT id FROM ban_appeals WHERE user_id = ?", (self.member_id,)
            ).fetchone()["id"]
        forbidden = member.post(
            f"/api/owner/appeals/{appeal_id}/resolve",
            json={"decision": "approved"},
            headers={"X-CSRF-Token": "member-csrf-token"},
        )
        self.assertEqual(forbidden.status_code, 403)

        approved = self.client.post(
            f"/api/owner/appeals/{appeal_id}/resolve",
            json={"decision": "approved", "note": "verified"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(self.create_member_client().get("/").status_code, 200)
        again = self.client.post(
            f"/api/owner/appeals/{appeal_id}/resolve",
            json={"decision": "rejected"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(again.status_code, 409)

    def test_incremental_messages_after_param(self):
        self.client.post(
            "/api/messages",
            json={"content": "one", "channel": "general"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        data = self.client.get("/api/messages?channel=general").get_json()
        last_id = data["messages"][-1]["id"]
        self.assertEqual(
            self.client.get(
                f"/api/messages?channel=general&after={last_id}"
            ).get_json()["messages"],
            [],
        )
        self.client.post(
            "/api/messages",
            json={"content": "two", "channel": "general"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        new_messages = self.client.get(
            f"/api/messages?channel=general&after={last_id}"
        ).get_json()["messages"]
        self.assertEqual([message["content"] for message in new_messages], ["two"])


    def test_owner_with_stale_ban_record_can_still_send_messages(self):
        with thinkbaby.app.app_context():
            database = thinkbaby.get_db()
            database.execute(
                "UPDATE users SET banned_at = '2026-01-01T00:00:00+00:00' WHERE id = ?",
                (self.owner_id,),
            )
            database.commit()
        response = self.client.post(
            "/api/messages",
            json={"content": "owner is fine", "channel": "general"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        self.assertEqual(response.status_code, 201)
        with thinkbaby.app.app_context():
            row = thinkbaby.get_db().execute(
                "SELECT banned_at FROM users WHERE id = ?", (self.owner_id,)
            ).fetchone()
        self.assertIsNone(row["banned_at"])


    def test_every_chat_banner_style_has_rendering_assets(self):
        styles = self.client.get("/static/thinkbaby-theme.css")
        css = styles.get_data()
        styles.close()
        for key in thinkbaby.CHAT_BANNER_STYLES:
            if key.startswith("flag-"):
                continue
            self.assertIn(
                ("chat-banner-" + key).encode(), css, f"missing CSS for {key}"
            )
        for artwork in (
            "snow-day-cutouts.svg",
            "winter-bus-stop-friends.svg",
            "woodland-critter-christmas.svg",
            "holiday-toy-train.svg",
            "pastel-sky-parade.svg",
        ):
            response = self.client.get(f"/static/banners/{artwork}")
            self.assertEqual(response.status_code, 200, artwork)
            self.assertEqual(
                ElementTree.fromstring(response.data).tag,
                "{http://www.w3.org/2000/svg}svg",
                artwork,
            )
            response.close()


if __name__ == "__main__":
    unittest.main()
