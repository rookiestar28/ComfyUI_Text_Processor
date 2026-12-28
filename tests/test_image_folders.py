import builtins
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from image_folder_support import VARIABLE, link_directory, make_folder_paths, use_modules

WINDOWS = os.name == "nt"


class _Case(unittest.TestCase):
    """Real folders below one temporary root: input, output, temp, a registered one and one outside."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stub, self.folders = make_folder_paths(self.root)
        self.registered = self.root / "photos"
        self.outside = self.root / "outside"
        for folder in (self.registered, self.outside):
            folder.mkdir()
        (self.outside / "secret.png").write_bytes(b"x")
        self.load(self.registered)

    def load(self, *registered):
        self.module, = use_modules(self, self.stub, "image_folders", registered=registered)

    def assert_folder(self, name, expected, **options):
        self.assertEqual(str(expected), self.module.resolve_folder(str(name), **options))

    def assert_refused(self, name, *, resolve="resolve_folder", **options):
        with self.assertRaises(self.module.FolderRefused):
            getattr(self.module, resolve)(name, **options)

    @contextlib.contextmanager
    def file_system_calls(self):
        """Records the text of every path that a file-system function receives."""
        seen = []

        def record(function):
            def spy(path, *args, **kwargs):
                seen.append(str(path))
                return function(path, *args, **kwargs)

            return spy

        targets = [
            (os, "stat"), (os, "lstat"), (os, "scandir"), (os, "listdir"), (builtins, "open"),
            (os.path, "realpath"), (os.path, "isdir"), (os.path, "isfile"), (os.path, "exists"),
        ]
        patchers = [mock.patch.object(owner, name, record(getattr(owner, name))) for owner, name in targets]
        for patcher in patchers:
            patcher.start()
        try:
            yield seen
        finally:
            for patcher in reversed(patchers):
                patcher.stop()


class VariableTests(_Case):
    def registered_folders(self, value):
        return self.module._registered_folders(value)

    def test_unset_and_empty_register_nothing(self):
        for value in ("", "   ", os.pathsep, '""', f'"{os.pathsep}"'):
            with self.subTest(value=value), self.assertNoLogs(self.module.logger):
                self.assertEqual((), self.registered_folders(value))
        with mock.patch.dict(os.environ, clear=True):
            sys.modules.pop("image_folders", None)
            import image_folders

            self.assertEqual((), image_folders._REGISTERED_FOLDERS)

    def test_several_entries_with_spaces_and_quotes(self):
        first, second = str(self.registered), str(self.outside)
        separator = os.pathsep
        for value in (
            f"{first}{separator}{second}",
            f"  {first} {separator} {second}{separator}",
            f'"{first}{separator}{second}"',
            f"'{first}{separator}{second}'",
            f'"{first}"{separator}"{second}"',
            f"'{first}'{separator}'{second}'",
        ):
            with self.subTest(value=value), self.assertNoLogs(self.module.logger):
                self.assertEqual((first, second), self.registered_folders(value))

    def test_a_folder_that_does_not_exist_yet_stays_registered(self):
        later = self.root / "later"
        self.load(later)
        self.assert_refused(str(later))

        later.mkdir()

        self.assert_folder(later, later)

    def test_a_change_after_import_has_no_effect(self):
        with mock.patch.dict(os.environ, {VARIABLE: str(self.outside)}):
            self.assert_refused(str(self.outside))

    def test_bad_entries_are_ignored_with_one_warning_per_kind_and_no_path(self):
        cases = {
            "nt": (
                ["photos", "\\photos", "D:photos", "\\\\nas", "D:\\", "D:\\photos\\..", "\\\\?\\C:\\a", "\\\\.\\pipe"],
                ["D:\\photos", "\\\\nas\\photos"],
                3,
            ),
            "posix": (["photos", "./photos", "\\photos", "/", "//"], ["/photos", "/a b/c"], 2),
        }
        for platform, (bad, good, kinds) in cases.items():
            separator = ";" if platform == "nt" else ":"
            value = separator.join(bad + good)
            with self.subTest(platform=platform), mock.patch.object(os, "name", platform), mock.patch.object(
                os, "pathsep", separator
            ):
                with self.assertLogs(self.module.logger, "WARNING") as logs:
                    folders = self.module._registered_folders(value)
                self.assertEqual(len(good), len(folders), folders)
                self.assertEqual(kinds, len(logs.records))
                for record in logs.records:
                    self.assertNotIn("photos", record.getMessage())


class AbsoluteNameTests(_Case):
    def test_one_rule_for_absolute_names_on_both_platforms(self):
        expected = {
            "nt": {
                "D:\\x": True, "D:/x": True, "D:\\": True, "\\\\host\\share": True, "//host/share/x": True,
                "D:x": False, "D:": False, "\\x": False, "/x": False, "\\\\host": False, "\\\\\\x": False,
                "x": False,
            },
            "posix": {"/x": True, "//x": True, "\\x": False, "D:\\x": False, "x": False},
        }
        for platform, names in expected.items():
            for name, absolute in names.items():
                with self.subTest(platform=platform, name=name), mock.patch.object(os, "name", platform):
                    self.assertEqual(absolute, self.module._is_absolute(name))

    def test_each_allowed_folder_is_accepted_itself_and_below(self):
        for folder in (*self.folders.values(), self.registered):
            with self.subTest(folder=folder.name):
                (folder / "sub").mkdir()
                self.assert_folder(folder, folder)
                self.assert_folder(folder / "sub", folder / "sub")
                self.assert_folder(f'  "{folder / "sub"}"  ', folder / "sub")

    def test_a_sibling_with_the_same_prefix_is_outside(self):
        sibling = self.root / "photos_private"
        sibling.mkdir()

        self.assert_refused(str(sibling))
        self.assert_refused(str(self.root))

    @unittest.skipUnless(WINDOWS, "Windows names ignore case and accept both slashes")
    def test_case_and_slash_variants_on_windows(self):
        (self.registered / "sub").mkdir()
        expected = self.registered / "sub"

        self.assert_folder(str(expected).upper(), expected)
        self.assert_folder(str(expected).lower(), expected)
        self.assert_folder(expected.as_posix(), expected)

    def test_unregistered_names_reach_no_file_system_function(self):
        names = ["/nowhere-secret/x"]
        if WINDOWS:
            names = ["\\\\attacker-secret\\share\\x", "//attacker-secret/share", "Q:\\nowhere-secret\\x"]
        for name in names:
            for resolve in ("resolve_folder", "resolve_file"):
                with self.subTest(name=name, resolve=resolve):
                    with self.file_system_calls() as seen:
                        self.assert_refused(name, resolve=resolve)
                    self.assertFalse([path for path in seen if "secret" in path], seen)

    def test_names_refused_by_text_reach_no_file_system_function(self):
        names = ["secret\0", "..", "secret/../x", "secret/.. ", "...", "   "]
        if WINDOWS:
            names += ["\\\\?\\C:\\secret", "\\\\.\\secret", "C:secret", "\\secret", "secret.png:stream", "\\\\secret"]
        for name in names:
            with self.subTest(name=name):
                with self.file_system_calls() as seen:
                    self.assert_refused(name)
                    self.assert_refused(name, resolve="resolve_file")
                self.assertEqual([], seen)

    def test_values_that_are_not_text_are_refused(self):
        for name in (None, 1, b"photos", ["photos"], ""):
            with self.subTest(name=name):
                self.assert_refused(name)
                self.assert_refused(name, resolve="resolve_file")

    @unittest.skipUnless(WINDOWS, "a share is a Windows form")
    def test_the_root_of_a_share_contains_its_files(self):
        contains = self.module._contains

        self.assertTrue(contains("\\\\nas\\photos", "\\\\nas\\photos"))
        self.assertTrue(contains("\\\\nas\\photos", "\\\\NAS\\Photos\\a.png"))
        self.assertTrue(contains("D:\\", "D:\\a.png"))
        self.assertFalse(contains("\\\\nas\\photos", "\\\\nas\\photos2\\a.png"))
        self.assertFalse(contains("\\\\nas\\photos", "D:\\photos\\a.png"))

    @unittest.skipUnless(WINDOWS, "drive letters are a Windows form")
    def test_a_folder_on_another_drive_does_not_hide_the_later_ones(self):
        self.load("Q:\\elsewhere", self.registered)

        self.assert_folder(self.registered, self.registered)


class RelativeNameTests(_Case):
    def test_the_input_folder_by_default_and_each_suffix(self):
        for name, folder in self.folders.items():
            (folder / "cats").mkdir()
            (folder / "cats" / "a.png").write_bytes(b"x")
            with self.subTest(name=name):
                self.assert_folder(f"cats [{name}]", folder / "cats")
                self.assertEqual(
                    str(folder / "cats" / "a.png"), self.module.resolve_file(f"cats/a.png [{name}]")
                )
        self.assert_folder("cats", self.folders["input"] / "cats")
        self.assert_folder("./cats", self.folders["input"] / "cats")

    def test_the_name_is_checked_again_after_the_suffix_is_split_off(self):
        # With the parent of the input folder registered, only the text rule after the split refuses "..".
        self.load(self.root)
        for name in (".. [input]", ".. [output]", "... [temp]", ".. /x [input]", "../x [output]"):
            with self.subTest(name=name):
                self.assert_refused(name)
                self.assert_refused(name, resolve="resolve_file")

    def test_parent_forms_and_empty_rests_are_refused(self):
        for name in ("..", "../outside", "sub/../..", "[input]", " [output]"):
            with self.subTest(name=name):
                self.assert_refused(name)

    def test_a_name_from_the_working_directory_is_used_when_it_is_allowed(self):
        (self.folders["input"] / "cats").mkdir()

        with mock.patch("os.getcwd", return_value=str(self.root)):
            self.assert_folder("input/cats", self.folders["input"] / "cats", working_directory=True)
            self.assert_refused("input/cats")

    def test_a_name_from_the_working_directory_outside_uses_the_input_folder(self):
        for folder in (self.root / "cats", self.folders["input"] / "cats"):
            folder.mkdir()

        with mock.patch("os.getcwd", return_value=str(self.root)):
            self.assert_folder("cats", self.folders["input"] / "cats", working_directory=True)

    def test_a_file_name_is_not_trimmed_but_a_folder_text_is(self):
        name = "'quoted'.png" if WINDOWS else " spaced.png"
        (self.folders["input"] / name).write_bytes(b"x")
        (self.folders["input"] / "cats").mkdir()

        self.assertEqual(str(self.folders["input"] / name), self.module.resolve_file(name))
        self.assert_folder("  'cats'  ", self.folders["input"] / "cats")

    def test_folder_paths_is_asked_at_each_call(self):
        other = self.root / "moved"
        other.mkdir()
        stub, folders = make_folder_paths(other)
        (folders["input"] / "cats").mkdir()

        sys.modules["folder_paths"] = stub

        self.assert_folder("cats", folders["input"] / "cats")

    def test_a_folder_is_not_a_file_and_a_file_is_not_a_folder(self):
        (self.registered / "a.png").write_bytes(b"x")

        self.assert_refused(str(self.registered), resolve="resolve_file")
        self.assert_refused(str(self.registered / "a.png"))


class LinkTests(_Case):
    def test_a_link_out_of_an_allowed_folder_is_refused(self):
        link_directory(self.outside, self.registered / "out")

        self.assert_refused(str(self.registered / "out"))
        self.assert_refused(str(self.registered / "out" / "secret.png"), resolve="resolve_file")
        self.assertFalse(self.module.is_allowed(self.registered / "out" / "secret.png"))

    def test_a_link_from_one_allowed_folder_into_another_is_accepted(self):
        (self.folders["output"] / "a.png").write_bytes(b"x")
        link_directory(self.folders["output"], self.registered / "out")

        self.assert_folder(self.registered / "out", self.folders["output"])
        self.assertTrue(self.module.is_allowed(self.registered / "out" / "a.png"))

    def test_an_allowed_folder_that_is_itself_a_link_is_read_by_both_names(self):
        link = self.root / "shortcut"
        link_directory(self.outside, link)
        self.load(link)

        self.assert_folder(link, self.outside)
        self.assert_folder(self.outside, self.outside)

    def test_a_linked_file_that_leads_out_is_refused(self):
        try:
            os.symlink(self.outside / "secret.png", self.registered / "a.png")
        except OSError as error:
            self.skipTest(f"file links cannot be created here: {type(error).__name__}")

        self.assert_refused(str(self.registered / "a.png"), resolve="resolve_file")


if __name__ == "__main__":
    unittest.main()
