"""Text Storage must never lose entries: damaged and unreadable files, and writes that fail half way."""

import builtins
import contextlib
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import text_storage

ENTRIES = {"first": "one", "second": "two", "third": "three"}
INTACT = json.dumps(ENTRIES, indent=2).encode()
DAMAGED = {
    "truncated": INTACT[:20],
    "empty": b"",
    "white space": b"  \r\n ",
    "a list": b'["first"]',
    "a number": b"7",
    "wrong encoding": '{"first": "caf\u00e9"}'.encode("latin-1"),
    "nested too deep": b"[" * 100_000,
}
ENTRY_NAME, ENTRY_CONTENT = "marker-name", "marker-content"


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.user, self.legacy = root / "user", root / "legacy"
        self.legacy.mkdir()
        for patcher in (
            mock.patch.object(text_storage, "PLUGIN_STORAGE_DIR", str(self.legacy)),
            mock.patch.object(text_storage, "_resolve_user_storage_dir", lambda: str(self.user)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.handler = text_storage.TextStorageHandler()
        self.json_file = self.user / "text_storage.json"

    def save(self, name=ENTRY_NAME, content=ENTRY_CONTENT, mode="overwrite", storage_format="json"):
        """Returns what the node printed."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.handler.save_text("", name, content, mode, storage_format)
        return output.getvalue()

    def files(self, folder=None):
        return sorted(path.name for path in (folder or self.user).iterdir())

    def damaged_copies(self):
        return sorted(self.user.glob("text_storage.json.damaged-*"))

    def stored(self):
        return json.loads(self.json_file.read_text(encoding="utf-8"))

    def assert_one_warning(self, output):
        warnings = [line for line in output.splitlines() if "Warning" in line]
        self.assertEqual(1, len(warnings), output)
        self.assertNotIn(ENTRY_NAME, warnings[0])
        self.assertNotIn(ENTRY_CONTENT, warnings[0])
        return warnings[0]


class DamagedFileTests(_Case):
    def test_a_save_keeps_the_damaged_bytes_under_a_new_name(self):
        for label, raw in DAMAGED.items():
            with self.subTest(label):
                for path in self.damaged_copies():
                    path.unlink()
                self.json_file.write_bytes(raw)

                output = self.save()

                copy, = self.damaged_copies()
                self.assertEqual(raw, copy.read_bytes())
                self.assertEqual({ENTRY_NAME: ENTRY_CONTENT}, self.stored())
                self.assertIn(copy.name, self.assert_one_warning(output))

    def test_add_mode_keeps_the_damaged_bytes_too(self):
        self.json_file.write_bytes(DAMAGED["truncated"])

        self.save(mode="add")

        copy, = self.damaged_copies()
        self.assertEqual(DAMAGED["truncated"], copy.read_bytes())

    def test_two_damaged_files_in_one_second_are_both_kept(self):
        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 1, 2, 3, 4, 5)

        with mock.patch.object(text_storage, "datetime", Frozen):
            for raw in (b"first damage", b"second damage", b"third damage"):
                self.json_file.write_bytes(raw)
                self.save()

        self.assertEqual(
            [b"first damage", b"second damage", b"third damage"],
            [path.read_bytes() for path in self.damaged_copies()],
        )

    def test_a_failed_rename_writes_nothing(self):
        self.json_file.write_bytes(DAMAGED["truncated"])
        replace = os.replace

        def refuse(source, target):
            if os.path.basename(source) == "text_storage.json":
                raise PermissionError(13, "held")
            replace(source, target)

        with mock.patch("os.replace", refuse), mock.patch("time.sleep"):
            output = self.save()

        self.assertEqual(DAMAGED["truncated"], self.json_file.read_bytes())
        self.assertEqual(["text_storage.json"], self.files())
        self.assert_one_warning(output)

    def test_an_unreadable_file_is_left_alone(self):
        self.json_file.write_bytes(INTACT)
        with self.unreadable(self.json_file):
            output = self.save()
            self.assertEqual([], self.handler.get_all_keys())
            self.assertEqual("", self.handler.read_content("first"))

        self.assertEqual(INTACT, self.json_file.read_bytes())
        self.assertEqual(["text_storage.json"], self.files())
        self.assert_one_warning(output)

    @contextlib.contextmanager
    def unreadable(self, target):
        real_open = builtins.open

        def guarded(file, mode="r", *args, **kwargs):
            if "r" in mode and os.path.realpath(file) == os.path.realpath(target):
                raise PermissionError(13, "locked")
            return real_open(file, mode, *args, **kwargs)

        with mock.patch("builtins.open", guarded):
            yield

    def test_a_byte_order_mark_is_not_damage(self):
        self.json_file.write_bytes(b"\xef\xbb\xbf" + INTACT)

        self.assertEqual(sorted(ENTRIES), self.handler.get_all_keys())
        self.save()

        self.assertEqual({**ENTRIES, ENTRY_NAME: ENTRY_CONTENT}, self.stored())
        self.assertEqual([], self.damaged_copies())

    def test_listing_and_reading_work_beside_a_damaged_file_in_either_folder(self):
        states = [*DAMAGED.values(), None]
        for good, bad in ((self.user, self.legacy), (self.legacy, self.user)):
            (good / "text_storage.json").write_bytes(INTACT)
            for raw in states:
                with self.subTest(bad=bad.name, raw=raw and raw[:10]):
                    target = bad / "text_storage.json"
                    target.unlink(missing_ok=True)
                    if raw is not None:
                        target.write_bytes(raw)

                    keys = text_storage.TextStorageReader.INPUT_TYPES()["required"]["text_key"][0]
                    with contextlib.redirect_stdout(io.StringIO()):
                        content = text_storage.TextStorageReader().read_text("second")

                    self.assertEqual(sorted(ENTRIES), keys)
                    self.assertEqual(("two",), content)

    def test_delete_leaves_a_damaged_file_as_it_is(self):
        for bad, good in ((self.user, self.legacy), (self.legacy, self.user)):
            with self.subTest(bad=bad.name):
                (bad / "text_storage.json").write_bytes(DAMAGED["truncated"])
                (good / "text_storage.json").write_bytes(INTACT)

                self.save(name="second", mode="delete")

                self.assertEqual(DAMAGED["truncated"], (bad / "text_storage.json").read_bytes())
                self.assertEqual(
                    {"first": "one", "third": "three"}, json.loads((good / "text_storage.json").read_text())
                )
                self.assertEqual(["text_storage.json"], self.files(bad))

    def test_a_txt_save_beside_a_damaged_json_file_leaves_it_alone(self):
        self.json_file.write_bytes(DAMAGED["truncated"])

        output = self.save(name="note", content="text", storage_format="txt")

        self.assertEqual(b"text", (self.user / "note.txt").read_bytes())
        self.assertEqual(DAMAGED["truncated"], self.json_file.read_bytes())
        self.assertEqual([], self.damaged_copies())
        self.assertNotIn("Warning", output)


class SafeWriteTests(_Case):
    def setUp(self):
        super().setUp()
        self.json_file.write_bytes(INTACT)
        self.txt_file = self.user / "note.txt"
        self.txt_file.write_bytes(b"old note")
        self.before = self.files()

    def assert_untouched(self):
        self.assertEqual(INTACT, self.json_file.read_bytes())
        self.assertEqual(b"old note", self.txt_file.read_bytes())
        self.assertEqual(self.before, self.files())

    def operations(self):
        yield "json save", lambda: self.save()
        yield "txt save", lambda: self.save(name="note", storage_format="txt")
        yield "delete", lambda: self.save(name="second", mode="delete")

    def test_a_fault_in_each_step_keeps_the_old_file_and_leaves_nothing_behind(self):
        for step in ("os.fsync", "os.replace"):
            for label, operation in self.operations():
                if label == "delete":
                    self.txt_file.write_bytes(b"old note")
                with self.subTest(step=step, operation=label):
                    with mock.patch(step, side_effect=OSError(28, "no space")), self.assertRaises(OSError):
                        operation()
                    self.assert_untouched()

    def test_text_that_cannot_be_encoded_keeps_the_old_txt_file(self):
        with self.assertRaises(UnicodeEncodeError):
            self.save(name="note", content="broken \ud800", storage_format="txt")

        self.assert_untouched()

    def test_one_held_replace_is_retried(self):
        replace = os.replace
        calls = []

        def held_once(source, target):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError(13, "held")
            replace(source, target)

        with mock.patch("os.replace", held_once), mock.patch("time.sleep"):
            self.save()

        self.assertEqual(2, len(calls))
        self.assertEqual(ENTRY_CONTENT, self.stored()[ENTRY_NAME])

    def test_a_replace_that_stays_held_gives_up(self):
        with mock.patch("os.replace", side_effect=PermissionError(13, "held")) as replace, mock.patch(
            "time.sleep"
        ) as sleep, self.assertRaises(PermissionError):
            self.save()

        self.assertGreater(replace.call_count, 1)
        self.assertLessEqual(sum(call.args[0] for call in sleep.call_args_list), 1.5)
        self.assert_untouched()

    def test_a_read_only_file_is_not_replaced(self):
        for target, operation in (
            (self.json_file, lambda: self.save()),
            (self.txt_file, lambda: self.save(name="note", storage_format="txt")),
        ):
            with self.subTest(target=target.name):
                os.chmod(target, stat.S_IREAD)
                try:
                    with self.assertRaises(PermissionError):
                        operation()
                    self.assert_untouched()
                finally:
                    os.chmod(target, stat.S_IREAD | stat.S_IWRITE)

    def test_the_new_file_takes_the_mode_of_the_old_one_before_it_has_content(self):
        sizes = []
        copymode = shutil.copymode

        names = []

        def record(source, target):
            sizes.append((os.path.basename(source), os.path.getsize(target)))
            names.append(os.path.basename(target))
            copymode(source, target)

        with mock.patch("shutil.copymode", record):
            self.save()

        self.assertEqual([("text_storage.json", 0)], sizes)
        # The key list shows every .txt file, so the temporary file must not be one.
        self.assertFalse(names[0].endswith(".txt"), names)

    @unittest.skipIf(os.name == "nt", "Windows has no permission bits beyond read-only")
    def test_the_permission_bits_are_kept(self):
        os.chmod(self.json_file, 0o600)

        self.save()

        self.assertEqual(0o600, stat.S_IMODE(os.stat(self.json_file).st_mode))

    def test_a_file_without_write_access_is_not_replaced(self):
        with mock.patch("os.access", return_value=False), self.assertRaises(PermissionError):
            self.save()

        self.assert_untouched()

    def test_a_false_answer_from_exists_loses_nothing(self):
        real_exists = os.path.exists

        def absent(path):
            return False if str(path).endswith("text_storage.json") else real_exists(path)

        with mock.patch("os.path.exists", absent):
            with contextlib.redirect_stdout(io.StringIO()):
                self.handler = text_storage.TextStorageHandler()
            self.assertEqual(INTACT, self.json_file.read_bytes())
            self.save()

        self.assertEqual({**ENTRIES, ENTRY_NAME: ENTRY_CONTENT}, self.stored())

    def test_a_file_that_cannot_be_examined_is_not_replaced(self):
        real_stat, real_exists = os.stat, os.path.exists

        def is_target(path):
            return str(path).endswith("text_storage.json")

        def no_stat(path, *args, **kwargs):
            if is_target(path):
                raise PermissionError(13, "no access")
            return real_stat(path, *args, **kwargs)

        def absent(path):
            return False if is_target(path) else real_exists(path)

        with mock.patch("os.stat", no_stat), mock.patch("os.path.exists", absent):
            with contextlib.redirect_stdout(io.StringIO()):
                handler = text_storage.TextStorageHandler()  # first creation must not replace
            self.assertEqual(INTACT, self.json_file.read_bytes())
            with self.assertRaises(OSError), contextlib.redirect_stdout(io.StringIO()):
                handler.save_text("", "new", "value", "overwrite", "json")

        self.assert_untouched()


class UnchangedBehaviorTests(_Case):
    def test_intact_files_get_the_same_bytes_as_before(self):
        reference = self.user.parent / "reference"
        content = "line one\nline two\n\u00e9\u4e2d"
        for name in ("a", "b"):
            self.save(name=name, content=content)
        with open(reference, "w", encoding="utf-8") as handle:
            json.dump({"a": content, "b": content}, handle, indent=2)
        self.assertEqual(reference.read_bytes(), self.json_file.read_bytes())

        self.save(name="note", content=content, storage_format="txt")
        with open(reference, "w", encoding="utf-8") as handle:
            handle.write(content)
        self.assertEqual(reference.read_bytes(), (self.user / "note.txt").read_bytes())

    def test_a_new_store_is_an_empty_object(self):
        self.assertEqual({}, self.stored())
        self.assertEqual(["text_storage.json"], self.files())

    def test_a_link_is_written_through_and_stays_a_link(self):
        real = self.user.parent / "real.json"
        real.write_bytes(INTACT)
        self.json_file.unlink()
        try:
            os.symlink(real, self.json_file)
        except OSError as error:
            self.skipTest(f"file links cannot be created here: {type(error).__name__}")

        self.save()

        self.assertTrue(self.json_file.is_symlink())
        self.assertEqual(ENTRY_CONTENT, json.loads(real.read_text())[ENTRY_NAME])

    def test_the_writer_writes_to_the_resolved_target(self):
        # Covers link resolution on hosts where a file link cannot be made.
        target, name = self.user.parent / "target.txt", self.user / "link.txt"
        target.write_bytes(b"old")
        realpath = os.path.realpath

        with mock.patch(
            "os.path.realpath", lambda path, **kw: str(target) if path == str(name) else realpath(path, **kw)
        ):
            text_storage._write_text_safely(str(name), "new")

        self.assertEqual(b"new", target.read_bytes())
        self.assertFalse(name.exists())


if __name__ == "__main__":
    unittest.main()
