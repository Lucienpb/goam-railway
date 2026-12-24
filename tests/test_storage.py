import json
import io
import os
import tempfile
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import bcrypt
import psycopg
from PIL import Image
from psycopg.conninfo import make_conninfo

from auth.auth import (
    authenticate,
    change_password,
    create_recovery_code,
    create_user,
    get_photo,
    get_user,
    register_user,
    recover_password,
    reset_password,
    update_user,
    verify_user,
)
from migrate import load_import, migrate
from migrate_usernames import load_mapping, migrate_usernames
from utils.storage import (
    ConcurrentUpdateError,
    complete_handicap_lookup_run,
    create_handicap_lookup_run,
    document_name,
    initialize,
    read_document,
    update_document,
    write_document,
)


def make_source(path):
    documents = {
        "course_data.json": {"Course": {"tees": {"Tee": {"slope": 113, "rating": 72, "par": 72}}}},
        "players.json": [{"name": "Test Player", "email": "admin@example.test",
                          "team": "Team", "membership": "1234", "handicap_index": 12}],
        "pairings.json": {"Jan'26": {"course": "Course", "fourballs": [
            {"fourball": 1, "players": ["Test Player"]}
        ]}},
        "goam_scores.json": {"Jan'26": {"course": "Course", "players": [
            {"name": "Test Player", "strokes": 90, "ips": 30, "team": "Team"}
        ]}},
        "scorecard_template.json": [{"Name": "", "IPS": ""}],
        "user.json": {
            "Admin@Example.Test": {
                "password_hash": bcrypt.hashpw(b"old-password", bcrypt.gensalt(rounds=4)).decode(),
                "password": "discard this legacy field",
                "role": "admin",
                "verified": True,
            }
        },
    }
    for name, value in documents.items():
        (path / name).write_text(json.dumps(value), encoding="utf-8")
    (path / "profile_photos").mkdir()
    image = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(image, format="JPEG")
    (path / "profile_photos" / "admin@example.test.jpg").write_bytes(image.getvalue())
    (path / "usernames.json").write_text(json.dumps({
        "admin@example.test": {"username": "Test.Player", "name": "Test Player"}
    }), encoding="utf-8")


class ImportValidationTests(unittest.TestCase):
    def test_import_preserves_accounts_and_removes_legacy_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            documents, users = load_import(path, load_mapping(path / "usernames.json"))
            self.assertEqual(len(documents), 5)
            self.assertEqual(users["admin@example.test"][1], (path / "profile_photos" / "admin@example.test.jpg").read_bytes())
            self.assertNotIn("password", users["admin@example.test"][0])

    def test_import_rejects_duplicate_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            users = json.loads((path / "user.json").read_text())
            users["admin@example.test"] = users["Admin@Example.Test"]
            (path / "user.json").write_text(json.dumps(users), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_import(path, load_mapping(path / "usernames.json"))

    def test_import_converts_legacy_nan_to_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            (path / "goam_scores.json").write_text('{"Jan": {"fines": NaN}}', encoding="utf-8")
            documents, _ = load_import(path, load_mapping(path / "usernames.json"))
            self.assertIsNone(documents["data/goam_scores.json"]["Jan"]["fines"])

    def test_import_rejects_infinity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            (path / "goam_scores.json").write_text('{"Jan": {"fines": Infinity}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Infinity"):
                load_import(path, load_mapping(path / "usernames.json"))

    def test_rejects_invalid_document_paths(self):
        for path in ("../data/users.json", "data/../user.json", "/data/user.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                document_name(path)


class UsernameMigrationTests(unittest.TestCase):
    def test_migration_preserves_account_and_replaces_email_identity(self):
        with tempfile.TemporaryDirectory() as tmp, patch("migrate_usernames.connect") as connect:
            path = Path(tmp)
            make_source(path)
            database = connect.return_value.__enter__.return_value
            database.execute.return_value.fetchall.return_value = [
                ("admin@example.test", {
                    "role": "admin", "verified": True, "password_hash": "hash",
                    "email": "admin@example.test",
                }),
            ]
            migrate_usernames(path / "usernames.json")
            calls = database.execute.call_args_list
            update = next(call for call in calls if call.args[0].startswith("UPDATE goam_users"))
            self.assertEqual(update.args[1][0], "test.player")
            self.assertEqual(update.args[1][1].obj["password_hash"], "hash")
            self.assertNotIn("email", update.args[1][1].obj)
            self.assertTrue(any("RENAME COLUMN email TO username" in call.args[0] for call in calls))

    def test_incomplete_mapping_does_not_update_accounts(self):
        with tempfile.TemporaryDirectory() as tmp, patch("migrate_usernames.connect") as connect:
            path = Path(tmp)
            make_source(path)
            database = connect.return_value.__enter__.return_value
            database.execute.return_value.fetchall.return_value = [
                ("admin@example.test", {"role": "admin", "verified": True}),
                ("other@example.test", {"role": "member", "verified": True}),
            ]
            with self.assertRaisesRegex(ValueError, "every existing account"):
                migrate_usernames(path / "usernames.json")
            self.assertFalse(any("UPDATE goam_users" in call.args[0]
                                 for call in database.execute.call_args_list))

    def test_duplicate_usernames_are_rejected_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp:
            mapping = Path(tmp) / "mapping.json"
            mapping.write_text(json.dumps({
                "first@example.test": {"username": "New.Member", "name": "New Member"},
                "second@example.test": {"username": "new.member", "name": "Another Member"},
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unique"):
                load_mapping(mapping)


class DatabaseUrlConfigurationTests(unittest.TestCase):
    @patch("utils.storage.psycopg.connect")
    @patch("utils.storage.config", return_value="postgresql://local-test")
    def test_connect_falls_back_to_decouple_configuration(self, config_mock, connect_mock):
        from utils.storage import connect

        with patch.dict(os.environ, {"DATABASE_URL": ""}):
            connect()

        config_mock.assert_called_once_with("DATABASE_URL", default=None)
        connect_mock.assert_called_once_with(
            "postgresql://local-test", connect_timeout=10
        )

    @patch("utils.storage.psycopg.connect")
    @patch("utils.storage.config")
    def test_process_environment_takes_precedence(self, config_mock, connect_mock):
        from utils.storage import connect

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://process"}):
            connect()

        config_mock.assert_not_called()
        connect_mock.assert_called_once_with(
            "postgresql://process", connect_timeout=10
        )


class RelationalDocumentReadTests(unittest.TestCase):
    @patch("utils.storage.connect")
    def test_relational_dataset_does_not_fall_back_to_document_json(self, connect_mock):
        connection = MagicMock()
        connect_mock.return_value.__enter__.return_value = connection
        connection.execute.return_value.fetchone.return_value = None

        self.assertEqual(read_document("data/players.json"), (None, None))
        connection.execute.assert_called_once_with(
            "SELECT version FROM goam_dataset_versions WHERE name = %s",
            ("data/players.json",),
        )


class HandicapLookupStorageTests(unittest.TestCase):
    @patch("utils.storage.connect")
    def test_initialization_creates_lookup_history_table(self, connect_mock):
        connection = MagicMock()
        connect_mock.return_value.__enter__.return_value = connection

        initialize()

        statements = [call.args[0] for call in connection.execute.call_args_list]
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS goam_handicap_lookup_runs" in sql
                            for sql in statements))

    @patch("utils.storage.connect")
    def test_lookup_run_is_inserted_and_completed(self, connect_mock):
        connection = MagicMock()
        connect_mock.return_value.__enter__.return_value = connection
        connection.execute.return_value.fetchone.return_value = (42,)

        run_id = create_handicap_lookup_run([{"Membership": "00123"}])
        complete_handicap_lookup_run(
            run_id, [{"membership": "00123", "status": "OK"}], "completed"
        )

        self.assertEqual(run_id, 42)
        statements = [call.args[0] for call in connection.execute.call_args_list]
        self.assertIn("INSERT INTO goam_handicap_lookup_runs", statements[0])
        self.assertIn("UPDATE goam_handicap_lookup_runs", statements[1])


class NavigationTests(unittest.TestCase):
    def test_password_reset_invalidates_existing_session(self):
        from streamlit.testing.v1 import AppTest

        with patch("utils.storage.initialize"), \
             patch("auth.auth.get_user", return_value={
                 "verified": True, "role": "member", "credential_version": "new-version",
             }):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
            app.session_state["authenticated"] = True
            app.session_state["username"] = "test.member"
            app.session_state["credential_version"] = "old-version"
            app.session_state["last_activity"] = datetime.now()
            app.run()
            self.assertFalse(app.exception)
            self.assertTrue(any("password was reset" in entry.value for entry in app.warning))
            self.assertNotIn("authenticated", app.session_state)

    def test_grouped_navigation_and_admin_access(self):
        from streamlit.testing.v1 import AppTest

        with patch("utils.storage.initialize"), \
                 patch("auth.auth.get_user", return_value={"verified": True, "role": "admin"}) as get_user_mock, \
                 patch("auth.profile_page.show_profile_page"), \
                 patch("apps.course_map.show_course_map") as course_map_mock, \
                 patch("apps.scores_app.run_scores_app") as scores_mock, \
                 patch("apps.pairing_app.run") as pairings_mock, \
                 patch("apps.handicap_lookup.show_batch_lookup") as batch_mock, \
                 patch("utils.handicap_calculator.load_course_data", return_value=None):
                app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
                app.session_state["authenticated"] = True
                app.session_state["username"] = "test.player"
                app.session_state["last_activity"] = datetime.now()
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(
                    [expander.label for expander in app.sidebar.expander],
                    ["📘 Scores", "🏌️ Handicap", "⛳ Pairings", "🛠️ Admin"],
                )
                self.assertIn("Course Map", [button.label for button in app.sidebar.expander[3].button])
                self.assertNotIn("Course Map", [button.label for button in app.sidebar.expander[1].button])

                next(button for button in app.sidebar.button if button.label == "Scorecards").click().run()
                self.assertFalse(app.exception)
                scores_mock.assert_called_with("scorecards")
                next(button for button in app.sidebar.button if button.label == "4-Ball Generation").click().run()
                self.assertFalse(app.exception)
                pairings_mock.assert_called_with("generator")
                next(button for button in app.sidebar.button if button.label == "Batch Lookup").click().run()
                self.assertFalse(app.exception)
                batch_mock.assert_called_once_with(None)
                next(button for button in app.sidebar.button if button.label == "Course Map").click().run()
                self.assertFalse(app.exception)
                course_map_mock.assert_called_once_with(get_user_mock.return_value)

                get_user_mock.return_value["role"] = "member"
                app.run()
                self.assertFalse(app.exception)
                self.assertNotIn("🛠️ Admin", [expander.label for expander in app.sidebar.expander])
                self.assertNotIn("4-Ball Generation", [button.label for button in app.sidebar.button])
                self.assertNotIn("Batch Lookup", [button.label for button in app.sidebar.button])
                self.assertNotIn("Course Map", [button.label for button in app.sidebar.button])
                self.assertEqual(batch_mock.call_count, 1)
                self.assertEqual(course_map_mock.call_count, 1)


class RegistrationTests(unittest.TestCase):
    def test_registration_creates_unverified_member_account(self):
        from auth.auth import verify_password

        conn_patch = patch("auth.auth.connect")
        conn = conn_patch.start()
        self.addCleanup(conn_patch.stop)
        conn.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (
            "new.member",
        )
        self.assertEqual(register_user("New Member", "password-123", "0012345"), "New.Member")
        query, params = conn.return_value.__enter__.return_value.execute.call_args.args
        account = params[1].obj
        self.assertIn("ON CONFLICT DO NOTHING", query)
        self.assertEqual(params[0], "new.member")
        self.assertEqual(account["name"], "New Member")
        self.assertEqual(account["hna_number"], "0012345")
        self.assertEqual(account["role"], "member")
        self.assertFalse(account["verified"])
        self.assertTrue(verify_password("password-123", account["password_hash"]))
        register_user("Member Without Hna", "password-123")
        optional_account = conn.return_value.__enter__.return_value.execute.call_args.args[1][1].obj
        self.assertEqual(optional_account["hna_number"], "")

    def test_registration_rejects_invalid_values(self):
        for values in (
            ("", "password-123"),
            ("Member", "password-123"),
            (" New Member", "password-123"),
            ("New Member ", "password-123"),
            ("New  Member", "password-123"),
            ("New\tMember", "password-123"),
            ("New1 Member", "password-123"),
            ("New O'Brien", "password-123"),
            ("New -Member", "password-123"),
            ("New Member-", "password-123"),
            ("New A--Member", "password-123"),
            ("New Member", "short"),
            ("New Member", "password-123", "1" * 33),
            ("New Member", "password-123", "123\n456"),
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                register_user(*values)

    def test_registration_adds_suffix_for_taken_usernames(self):
        with patch("auth.auth.connect") as conn:
            database = conn.return_value.__enter__.return_value
            database.execute.return_value.fetchone.side_effect = [None, None, ("new.member3",)]
            username = register_user("New Member", "password-123")
        self.assertEqual(username, "New.Member3")
        self.assertEqual(
            [call.args[1][0] for call in database.execute.call_args_list],
            ["new.member", "new.member2", "new.member3"],
        )

    def test_registration_generates_username_from_all_names(self):
        with patch("auth.auth.connect") as conn:
            database = conn.return_value.__enter__.return_value
            database.execute.return_value.fetchone.return_value = ("anne-marie.élise.smith-jones",)
            username = register_user("Anne-Marie Élise Smith-Jones", "password-123")
            self.assertEqual(username, "Anne-Marie.Élise.Smith-Jones")
            self.assertEqual(
                database.execute.call_args.args[1][0], "anne-marie.élise.smith-jones"
            )

    def test_email_login_is_rejected_without_recording_email(self):
        with patch("auth.auth.connect") as conn:
            user, error = authenticate("member@example.test", "password-123")
        self.assertIsNone(user)
        self.assertIn("Invalid credentials", error)
        conn.assert_not_called()

    def test_approval_rejects_hna_number_used_by_another_approved_account(self):
        conn_patch = patch("auth.auth.connect")
        conn = conn_patch.start()
        self.addCleanup(conn_patch.stop)
        database = conn.return_value.__enter__.return_value
        database.execute.side_effect = [
            MagicMock(fetchone=MagicMock(return_value=({"hna_number": "0012345"},))),
            MagicMock(),
            MagicMock(fetchone=MagicMock(return_value=("approved.member",))),
        ]
        with self.assertRaisesRegex(ValueError, "already assigned"):
            verify_user("Pending.Member")
        self.assertIn(
            "data->>'verified' = 'true'",
            database.execute.call_args_list[2].args[0],
        )
        self.assertFalse(any(
            call.args[0].startswith("UPDATE goam_users")
            for call in database.execute.call_args_list
        ))

    def test_approval_without_hna_number_succeeds(self):
        conn_patch = patch("auth.auth.connect")
        conn = conn_patch.start()
        self.addCleanup(conn_patch.stop)
        database = conn.return_value.__enter__.return_value
        user = {"role": "member", "verified": False}
        database.execute.side_effect = [
            MagicMock(fetchone=MagicMock(return_value=(user,))),
            MagicMock(),
        ]
        verify_user("New.Member")
        self.assertTrue(database.execute.call_args.args[1][0].obj["verified"])
        self.assertEqual(database.execute.call_count, 2)

    def test_registration_form_requires_matching_passwords_and_shows_pending_status(self):
        from streamlit.testing.v1 import AppTest
        from auth import login_page

        with patch.object(login_page, "register_user", return_value="New.Member2") as register:
            app = AppTest.from_string(
                "from auth.login_page import show_login_page\nshow_login_page()"
            ).run()
            self.assertFalse(app.exception)
            self.assertEqual([title.value for title in app.title], ["GOAM Login"])
            self.assertIn("register_hna_number", [widget.key for widget in app.text_input])
            self.assertNotIn("register_username", [widget.key for widget in app.text_input])

            def fill_registration(password, confirmation):
                values = {
                    "register_hna_number": "0012345",
                    "register_password": password,
                    "register_password_confirm": confirmation,
                }
                for widget in app.text_input:
                    if widget.key in values:
                        widget.set_value(values[widget.key])
                    elif widget.label == "Full Name":
                        widget.set_value("New Member")

            fill_registration("password-123", "different-password")
            next(button for button in app.button if button.label == "Create Account").click().run()
            self.assertFalse(app.exception)
            register.assert_not_called()
            self.assertIn("Passwords do not match.", [error.value for error in app.error])

            fill_registration("password-123", "password-123")
            next(button for button in app.button if button.label == "Create Account").click().run()
            self.assertFalse(app.exception)
            register.assert_called_once_with(
                "New Member", "password-123", "0012345"
            )
            self.assertTrue(any("administrator must approve" in message.value for message in app.success))
            self.assertTrue(any("New.Member2" in message.value for message in app.success))

    def test_registration_shows_read_only_username_preview(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(
            "from auth.login_page import show_login_page\nshow_login_page()"
        ).run()
        name = next(widget for widget in app.text_input if widget.label == "Full Name")
        name.set_value("Mary Anne Smith-Jones").run()
        preview = next(widget for widget in app.text_input if widget.label == "Username (preview)")
        self.assertTrue(preview.disabled)
        self.assertEqual(preview.value, "Mary.Anne.Smith-Jones")
        next(widget for widget in app.text_input if widget.label == "Full Name").set_value("Mary  Smith").run()
        preview = next(widget for widget in app.text_input if widget.label == "Username (preview)")
        self.assertEqual(preview.value, "")
        self.assertTrue(any("final username" in caption.value for caption in app.caption))

    def test_admin_shows_duplicate_hna_approval_error(self):
        from streamlit.testing.v1 import AppTest
        from auth import admin_page

        with patch.object(
            admin_page,
            "list_users",
            return_value={
                "pending@example.test": {
                    "role": "member",
                    "verified": False,
                    "hna_number": "0012345",
                }
            },
        ), patch.object(
            admin_page,
            "verify_user",
            side_effect=ValueError("This HNA number is already assigned to another approved account."),
        ):
            app = AppTest.from_string(
                "from auth.admin_page import show_admin_page\n"
                "show_admin_page('admin@example.test')"
            ).run()
            next(button for button in app.button if button.label == "Verify user").click().run()
        self.assertFalse(app.exception)
        self.assertIn(
            "This HNA number is already assigned to another approved account.",
            [error.value for error in app.error],
        )

    def test_admin_shows_approval_success(self):
        from streamlit.testing.v1 import AppTest
        from auth import admin_page

        with patch.object(
            admin_page,
            "list_users",
            return_value={
                "pending@example.test": {
                    "role": "member",
                    "verified": False,
                }
            },
        ), patch.object(admin_page, "verify_user", return_value=[]):
            app = AppTest.from_string(
                "from auth.admin_page import show_admin_page\n"
                "show_admin_page('admin@example.test')"
            ).run()
            next(button for button in app.button if button.label == "Verify user").click().run()

        self.assertFalse(app.exception)
        self.assertIn("User approved.", [message.value for message in app.success])

    def test_profile_displays_registered_hna_number_without_linked_player(self):
        from streamlit.testing.v1 import AppTest
        from auth import profile_page

        with patch.object(
            profile_page, "get_user",
            return_value={"name": "New Member", "hna_number": "0012345", "role": "member"},
        ), patch.object(profile_page, "get_player_name", return_value=None), \
             patch.object(profile_page, "get_photo", return_value=None), \
             patch.object(profile_page, "load_json", return_value=[]):
            app = AppTest.from_string(
                "from auth.profile_page import show_profile_page\n"
                "show_profile_page('new@example.test')"
            ).run()
        self.assertFalse(app.exception)
        self.assertIn("HNA Membership: 0012345", [entry.value for entry in app.text])


class RecoveryCodeTests(unittest.TestCase):
    def setUp(self):
        self.user = {
            "role": "member",
            "verified": True,
            "password_hash": bcrypt.hashpw(b"old-password", bcrypt.gensalt(rounds=4)).decode(),
        }
        self.connection = MagicMock()
        self.connection.execute.side_effect = self.execute
        connect_patch = patch("auth.auth.connect")
        self.connect = connect_patch.start()
        self.addCleanup(connect_patch.stop)
        self.connect.return_value.__enter__.return_value = self.connection

    def execute(self, statement, params):
        result = MagicMock()
        if statement.startswith("SELECT data FROM goam_users"):
            result.fetchone.return_value = (self.user.copy(),) if params[0] == "test.member" else None
        elif statement.startswith("UPDATE goam_users"):
            self.user = params[0].obj.copy()
        return result

    def test_member_can_use_code_once_and_replace_it(self):
        old_code = create_recovery_code("Test.Member", "old-password")
        code = create_recovery_code("test.member", "old-password")
        self.assertNotEqual(old_code, code)
        self.assertNotIn(code, str(self.user))
        with self.assertRaisesRegex(ValueError, "Invalid recovery"):
            recover_password("test.member", old_code, "new-password")
        recover_password("test.member", code, "new-password")
        self.assertTrue(bcrypt.checkpw(b"new-password", self.user["password_hash"].encode()))
        self.assertNotIn("recovery_code_hash", self.user)
        self.assertIn("credential_version", self.user)
        with self.assertRaisesRegex(ValueError, "Invalid recovery"):
            recover_password("test.member", code, "another-password")
        self.assertTrue(any("DELETE FROM goam_login_attempts" in call.args[0]
                            for call in self.connection.execute.call_args_list))

    def test_admin_unverified_and_invalid_credentials_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Current password"):
            create_recovery_code("test.member", "wrong")
        code = create_recovery_code("test.member", "old-password")
        for role, verified in (("admin", True), ("member", False)):
            self.user.update(role=role, verified=verified)
            with self.subTest(role=role, verified=verified):
                with self.assertRaisesRegex(ValueError, "only to approved members"):
                    create_recovery_code("test.member", "old-password")
                with self.assertRaisesRegex(ValueError, "Invalid recovery"):
                    recover_password("test.member", code, "new-password")
        with self.assertRaisesRegex(ValueError, "Invalid recovery"):
            recover_password("missing.member", code, "new-password")

    def test_password_or_role_change_revokes_code(self):
        create_recovery_code("test.member", "old-password")
        change_password("test.member", "old-password", "new-password")
        self.assertNotIn("recovery_code_hash", self.user)
        create_recovery_code("test.member", "new-password")
        update_user("test.member", lambda user: user.update(role="admin"))
        update_user("test.member", lambda user: user.update(role="member"))
        self.assertNotIn("recovery_code_hash", self.user)
        create_recovery_code("test.member", "new-password")
        reset_password("test.member", "admin-reset-password")
        self.assertNotIn("recovery_code_hash", self.user)
        self.assertIn("credential_version", self.user)

    def test_recovery_form_and_member_profile(self):
        from streamlit.testing.v1 import AppTest
        from auth import login_page, profile_page

        with patch.object(login_page, "recover_password") as recover:
            app = AppTest.from_string(
                "from auth.login_page import show_login_page\nshow_login_page()"
            ).run()
            app.text_input(key="recovery_username").set_value("Test.Member")
            next(input_ for input_ in app.text_input if input_.label == "Recovery code").set_value("saved-code")
            app.text_input(key="recovery_password").set_value("new-password")
            app.text_input(key="recovery_confirm").set_value("new-password")
            next(button for button in app.button if button.label == "Reset Password").click().run()
            self.assertFalse(app.exception)
            recover.assert_called_once_with("Test.Member", "saved-code", "new-password")
            self.assertTrue(any("Password reset" in message.value for message in app.success))

        with patch.object(profile_page, "get_user", return_value=self.user), \
             patch.object(profile_page, "get_player_name", return_value=None), \
             patch.object(profile_page, "get_photo", return_value=None), \
             patch.object(profile_page, "create_recovery_code", return_value="one-time-code") as create:
            app = AppTest.from_string(
                "from auth.profile_page import show_profile_page\nshow_profile_page('test.member')"
            ).run()
            next(input_ for input_ in app.text_input
                 if input_.label == "Current password for recovery code").set_value("old-password")
            next(button for button in app.button if button.label == "Create recovery code").click().run()
            self.assertFalse(app.exception)
            create.assert_called_once_with("test.member", "old-password")
            self.assertEqual(app.code[0].value, "one-time-code")

        self.user["role"] = "admin"
        with patch.object(profile_page, "get_user", return_value=self.user), \
             patch.object(profile_page, "get_player_name", return_value=None), \
             patch.object(profile_page, "get_photo", return_value=None):
            app = AppTest.from_string(
                "from auth.profile_page import show_profile_page\nshow_profile_page('test.member')"
            ).run()
            self.assertNotIn("Create recovery code", [button.label for button in app.button])


@unittest.skipUnless(os.environ.get("GOAM_TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class PostgresTests(unittest.TestCase):
    def setUp(self):
        self.original_url = os.environ.get("DATABASE_URL")
        self.test_url = os.environ["GOAM_TEST_DATABASE_URL"]
        self.schema = "goam_test_" + uuid.uuid4().hex
        with psycopg.connect(self.test_url, autocommit=True) as conn:
            conn.execute(psycopg.sql.SQL("CREATE SCHEMA {}").format(psycopg.sql.Identifier(self.schema)))
        os.environ["DATABASE_URL"] = make_conninfo(self.test_url, options=f"-c search_path={self.schema}")

    def tearDown(self):
        if self.original_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = self.original_url
        with psycopg.connect(self.test_url, autocommit=True) as conn:
            conn.execute(psycopg.sql.SQL("DROP SCHEMA {} CASCADE").format(psycopg.sql.Identifier(self.schema)))

    def test_member_recovery_from_login_screen(self):
        from streamlit.testing.v1 import AppTest

        initialize()
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
        next(input_ for input_ in app.text_input if input_.label == "Full Name").set_value(
            "Anne-Marie \u0130pek Member"
        )
        app.text_input(key="register_password").set_value("old-password")
        app.text_input(key="register_password_confirm").set_value("old-password")
        next(button for button in app.button if button.label == "Create Account").click().run()
        username = "Anne-Marie.\u0130pek.Member"
        self.assertFalse(app.exception)
        self.assertTrue(any(username in entry.value for entry in app.success))
        verify_user(username)
        app.text_input[0].set_value(username)
        app.text_input[1].set_value("old-password")
        next(button for button in app.button if button.label == "Login").click().run()
        self.assertFalse(app.exception)
        next(input_ for input_ in app.text_input
             if input_.label == "Current password for recovery code").set_value("old-password")
        next(button for button in app.button if button.label == "Create recovery code").click().run()
        self.assertFalse(app.exception)
        code = app.code[0].value
        next(button for button in app.sidebar.button if button.label == "🚪 Logout").click().run()
        app.text_input(key="recovery_username").set_value(username)
        next(input_ for input_ in app.text_input if input_.label == "Recovery code").set_value(code)
        app.text_input(key="recovery_password").set_value("new-password")
        app.text_input(key="recovery_confirm").set_value("new-password")
        next(button for button in app.button if button.label == "Reset Password").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Password reset" in message.value for message in app.success))
        app.text_input[0].set_value(username)
        app.text_input[1].set_value("new-password")
        next(button for button in app.button if button.label == "Login").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.session_state["authenticated"])

    def test_offline_username_migration_preserves_account_and_removes_email(self):
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            conn.execute("CREATE TABLE goam_users (email TEXT PRIMARY KEY, data JSONB NOT NULL, photo BYTEA)")
            conn.execute("CREATE TABLE goam_login_attempts (email TEXT PRIMARY KEY, failed INT NOT NULL, last_fail TIMESTAMPTZ NOT NULL)")
            password_hash = bcrypt.hashpw(b"old-password", bcrypt.gensalt(rounds=4)).decode()
            conn.execute(
                "INSERT INTO goam_users VALUES (%s, %s, %s)",
                ("admin@example.test", psycopg.types.json.Jsonb({
                    "role": "admin", "verified": True, "password_hash": password_hash,
                    "email": "admin@example.test",
                }), b"photo"),
            )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            migrate_usernames(path / "usernames.json")
        self.assertIsNotNone(authenticate("TEST.PLAYER", "old-password")[0])
        self.assertEqual(get_photo("test.player"), b"photo")
        self.assertNotIn("email", get_user("test.player"))

    def test_full_import_and_database_workflows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            migrate(path, path / "usernames.json")
            self.assertEqual(get_photo("test.player"), (path / "profile_photos" / "admin@example.test.jpg").read_bytes())
            self.assertNotIn("password", get_user("test.player"))
            self.assertIsNotNone(authenticate("TEST.PLAYER", "old-password")[0])
            with self.assertRaisesRegex(RuntimeError, "not empty"):
                migrate(path, path / "usernames.json")

        data, version = read_document("data/players.json")
        self.assertEqual(data[0]["name"], "Test Player")
        write_document("data/players.json", data, version)
        with self.assertRaises(ConcurrentUpdateError):
            write_document("data/players.json", [], version)
        update_document("data/goam_scores.json", lambda scores: {**scores, "Jan": {"players": []}}, {})
        self.assertIn("Jan", read_document("data/goam_scores.json")[0])

        create_user("First Member", "first.member", "password-123", "member")
        register_user("New Member", "password-123", "0012345")
        pending_user, pending_error = authenticate("new.member", "password-123")
        self.assertIsNone(pending_user)
        self.assertIn("not verified", pending_error)
        self.assertFalse(get_user("new.member")["verified"])
        self.assertEqual(get_user("new.member")["hna_number"], "0012345")
        verify_user("new.member")
        self.assertIsNotNone(authenticate("new.member", "password-123")[0])
        register_user("Second Member", "password-123", "0012345")
        with self.assertRaisesRegex(ValueError, "already assigned"):
            verify_user("second.member")
        self.assertFalse(get_user("second.member")["verified"])
        change_password("first.member", "password-123", "another-password")
        self.assertIsNone(authenticate("first.member", "password-123")[0])
        self.assertIsNotNone(authenticate("first.member", "another-password")[0])
        reset_password("first.member", "reset-password")
        self.assertIsNotNone(authenticate("first.member", "reset-password")[0])
        recovery_code = create_recovery_code("first.member", "reset-password")
        recover_password("first.member", recovery_code, "recovered-password")
        self.assertIsNotNone(authenticate("first.member", "recovered-password")[0])
        with self.assertRaises(ValueError):
            recover_password("first.member", recovery_code, "another-password")
        for _ in range(5):
            self.assertIsNone(authenticate("first.member", "wrong")[0])
        self.assertIn("Too many", authenticate("first.member", "recovered-password")[1])

    def test_streamlit_login_and_main_pages(self):
        from streamlit.testing.v1 import AppTest

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            make_source(path)
            migrate(path, path / "usernames.json")
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120).run()
        self.assertFalse(app.exception)
        app.text_input[0].set_value("test.player")
        app.text_input[1].set_value("old-password")
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.session_state["authenticated"])
        self.assertEqual(
            [expander.label for expander in app.sidebar.expander],
            ["📘 Scores", "🏌️ Handicap", "⛳ Pairings", "🛠️ Admin"],
        )
        for label in ("Leaderboards", "Scorecards", "Poster Scoreboard",
                      "Calculator", "Matrix", "4-Ball Generation",
                      "User Management", "Data Manager", "User Data"):
            with self.subTest(page=label):
                button = next(button for button in app.sidebar.button if button.label == label)
                button.click().run()
                self.assertFalse(app.exception, f"{label}: {app.exception}")

        write_document("data/generated_scorecard.json", {
            "month_key": "Feb'26",
            "course": "Course",
            "scorecard": [{"Name": "Test Player", "Fourball": 1, "Strokes": 88, "IPS": 32, "LIV": "Team"}],
        }, None)
        next(button for button in app.sidebar.button if button.label == "Scorecards").click().run()
        next(button for button in app.button if button.label == "Publish generated scorecard to GOAM scores").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(read_document("data/goam_scores.json")[0]["Feb'26"]["players"][0]["ips"], 32)

        update_user("test.player", lambda user: user.update(role="member"))
        app.run()
        self.assertFalse(app.exception)
        self.assertNotIn("🛠️ Admin", [expander.label for expander in app.sidebar.expander])
        self.assertNotIn("4-Ball Generation", [button.label for button in app.sidebar.button])
        self.assertNotIn("Data Manager", [button.label for button in app.sidebar.button])


if __name__ == "__main__":
    unittest.main()
