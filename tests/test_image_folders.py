import builtins
import codecs
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from image_folder_support import VARIABLE, link_directory, make_folder_paths, use_modules

WINDOWS = os.name == "nt"


ROOT = Path(__file__).resolve().parents[1]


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


class ListFileTests(_Case):
    """image_folders.txt: read at each request, and nothing from it survives a failure."""

    def write(self, content):
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        Path(self.module.LIST_FILE).write_bytes(data)

    def listed(self):
        return self.module._listed_folders()

    def warnings_of(self):
        """The folders of one read and the messages it printed."""
        with self.assertLogs(self.module.logger, "WARNING") as logs:
            folders = self.listed()
        messages = [record.getMessage() for record in logs.records]
        for message in messages:
            self.assertIn("image_folders.txt", message)
            self.assertNotIn(str(self.root), message)
            self.assertNotIn(os.path.dirname(self.module.LIST_FILE), message)
        return folders, messages

    def test_the_tests_never_point_at_the_pack_folder(self):
        self.assertNotEqual(Path(self.module.__file__).resolve().parent, Path(self.module.LIST_FILE).resolve().parent)

    def test_the_list_lies_beside_the_module(self):
        sys.modules.pop("image_folders", None)
        import image_folders

        self.assertEqual(
            Path(image_folders.__file__).resolve().parent / "image_folders.txt", Path(image_folders.LIST_FILE).resolve()
        )

    def test_without_a_file_nothing_is_added_and_nothing_is_said(self):
        with self.assertNoLogs(self.module.logger):
            self.assertEqual((), self.listed())
            self.assert_refused(str(self.outside))

    def test_comments_quotes_spaces_marks_and_line_ends(self):
        folders = [self.root / name for name in ("a;b", "\u7167\u7247", "with space")]
        content = "# a comment\n\n   \n   # indented\n" + f'"{folders[0]}"\n  {folders[1]}  \n\'{folders[2]}\'\n'
        for ending in ("\n", "\r\n", "\r"):
            for mark in (b"", codecs.BOM_UTF8):
                with self.subTest(ending=repr(ending), mark=bool(mark)), self.assertNoLogs(self.module.logger):
                    self.write(mark + content.replace("\n", ending).encode("utf-8"))
                    self.assertEqual(tuple(str(folder) for folder in folders), self.listed())

    def test_only_cr_and_lf_end_a_line(self):
        odd = f"{self.root}{os.sep}one\u2028two"
        self.write(f"{odd}\n")
        self.assertEqual((odd,), self.listed())

    def test_a_comment_behind_a_path_is_part_of_the_name(self):
        self.write(f"{self.outside} # mine\n")
        self.assert_refused(str(self.outside))

    def test_refused_entries_warn_once_per_kind(self):
        bad = ["secret-relative", os.path.abspath(os.sep), f"{self.root}{os.sep}secret{os.sep}..."]
        self.write("\n".join([*bad, str(self.outside)]))
        folders, messages = self.warnings_of()
        self.assertEqual((str(self.outside),), folders)
        self.assertEqual(3, len(messages))
        for message in messages:
            self.assertNotIn("secret", message)

    def test_exactly_the_size_limit_is_read_and_one_byte_more_is_not(self):
        line = f"{self.outside}\n#".encode("utf-8")
        self.write(line + b"x" * (64 * 1024 - len(line)))
        with self.assertNoLogs(self.module.logger):
            self.assertEqual((str(self.outside),), self.listed())

        self.write(line + b"x" * (64 * 1024 - len(line) + 1))
        folders, messages = self.warnings_of()

        self.assertEqual((), folders)
        self.assertEqual(1, len(messages))
        self.assertIn("64 KiB", messages[0])

    def test_text_that_is_not_utf8_gives_nothing(self):
        line = f"{self.outside}\n"
        cases = {
            "utf-16": line.encode("utf-16"),
            "utf-16-le without a mark": line.encode("utf-16-le"),
            "cp950": line.encode("utf-8") + "# \u7167\u7247".encode("cp950"),
            "nul": line.encode("utf-8") + b"\0",
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.write(data)
                folders, messages = self.warnings_of()
                self.assertEqual((), folders)
                self.assertEqual(1, len(messages))
                self.assertIn("UTF-8", messages[0])

    def test_a_folder_in_the_place_of_the_file_gives_nothing(self):
        os.mkdir(self.module.LIST_FILE)
        folders, messages = self.warnings_of()
        self.assertEqual((), folders)
        self.assertEqual(1, len(messages))
        self.assertIn("cannot be read", messages[0])

    def test_each_request_sees_the_file_as_it_is(self):
        for content, allowed in ((f"{self.outside}\n", True), ("", False), (f"{self.outside}\n", True), (None, False)):
            with self.subTest(content=content):
                if content is None:
                    os.remove(self.module.LIST_FILE)
                else:
                    self.write(content)
                if allowed:
                    self.assert_folder(self.outside, self.outside)
                else:
                    self.assert_refused(str(self.outside))

    def test_a_failure_after_a_good_state_allows_nothing_from_the_file(self):
        real_open = builtins.open

        def fail(path, *args, **kwargs):
            if str(path) == self.module.LIST_FILE:
                raise PermissionError("secret")
            return real_open(path, *args, **kwargs)

        for failure in ("not utf-8", "too large", "unreadable"):
            with self.subTest(failure):
                self.write(f"{self.outside}\n")
                self.assert_folder(self.outside, self.outside)
                with self.assertLogs(self.module.logger, "WARNING"):
                    if failure == "unreadable":
                        with mock.patch.object(builtins, "open", fail):
                            self.assert_refused(str(self.outside))
                    else:
                        self.write(b"\xff" if failure == "not utf-8" else b"#" * (64 * 1024 + 1))
                        self.assert_refused(str(self.outside))
                self.assert_folder(self.registered, self.registered)

    def test_the_variable_and_the_file_add_up(self):
        self.write(f"{self.outside}\n")
        self.assert_folder(self.registered, self.registered)
        self.assert_folder(self.outside, self.outside)

    def test_a_problem_warns_once_until_the_file_changes(self):
        self.write("secret-relative\n")
        self.assertEqual(1, len(self.warnings_of()[1]))
        with self.assertNoLogs(self.module.logger):
            self.listed()
            self.listed()

        self.write("secret-other\n")
        self.assertEqual(1, len(self.warnings_of()[1]))

        self.write(f"{self.outside}\n")
        with self.assertNoLogs(self.module.logger):
            self.listed()
        self.write("secret-other\n")
        self.assertEqual(1, len(self.warnings_of()[1]))

    def test_one_read_for_each_set_of_allowed_folders(self):
        self.write(f"{self.outside}\n")
        with self.file_system_calls() as seen:
            allowed = self.module.AllowedFolders()
            for path in (self.outside, self.registered, self.root / "elsewhere"):
                allowed.names(str(path))
                allowed.holds(str(path))
        self.assertEqual(1, seen.count(self.module.LIST_FILE))

    def test_a_link_out_of_a_listed_folder_is_refused(self):
        shared, private = self.root / "shared", self.root / "private"
        shared.mkdir()
        private.mkdir()
        link_directory(private, shared / "way-out")
        self.write(f"{shared}\n")
        self.assert_folder(shared, shared)
        self.assert_refused(str(shared / "way-out"))

    def test_names_outside_the_list_still_reach_no_file_system_function(self):
        self.write(f"{self.outside}\n")
        name = "\\\\attacker-secret\\share\\x" if WINDOWS else "/nowhere-secret/x"
        with self.file_system_calls() as seen:
            self.assert_refused(name)
        self.assertFalse([path for path in seen if "secret" in path], seen)

    def test_the_template_allows_nothing_by_itself(self):
        data = (ROOT / "image_folders.example.txt").read_bytes()
        self.assertFalse(data.startswith(codecs.BOM_UTF8))
        for line in data.decode("utf-8").splitlines():
            self.assertTrue(not line.strip() or line.startswith("#"), line)
        self.write(data)
        with self.assertNoLogs(self.module.logger):
            self.assertEqual((), self.listed())


@unittest.skipUnless(WINDOWS, "other names of a drive root are a Windows matter")
class DriveRootNameTests(_Case):
    """Texts that are not the root as written and that Windows reads as the root."""

    def forms(self):
        drive = self.root.drive
        return (
            f"{drive}\\...",
            f"{drive}\\. .",
            f"{drive}\\Users\\..\\...",
            f"{drive}\\::$INDEX_ALLOCATION",
            f"{drive}\\:$I30:$INDEX_ALLOCATION",
        )

    def assert_the_drive_stays_closed(self):
        secret = self.outside / "secret.png"
        self.assert_refused(str(secret), resolve="resolve_file")
        self.assertFalse(self.module.is_allowed(secret))

    def test_the_variable_takes_none_of_them(self):
        for form in self.forms():
            with self.subTest(form=form):
                with self.assertLogs("image_folders", "WARNING"):
                    self.load(form)
                self.assert_the_drive_stays_closed()

    def test_the_list_file_takes_none_of_them(self):
        for form in self.forms():
            with self.subTest(form=form):
                Path(self.module.LIST_FILE).write_bytes(f"{form}\n".encode("utf-8"))
                with self.assertLogs(self.module.logger, "WARNING"):
                    self.assert_the_drive_stays_closed()


class NodesFollowTheFileTests(_Case):
    def setUp(self):
        super().setUp()
        batch, mask, loader = use_modules(self, self.stub, "load_image_batch", "mask_nodes", "advanced_image_loader")
        self.list_file = Path(sys.modules["image_folders"].LIST_FILE)
        self.batch, self.mask, self.loader = batch.LoadImageBatch(), mask.TP_LoadMask(), loader.AdvancedImageLoader()
        self.shared = self.root / "shared"
        self.shared.mkdir()
        Image.new("RGB", (3, 2), (1, 2, 3)).save(self.shared / "b.png")

    def assert_all_three(self, allowed):
        image = str(self.shared / "b.png")
        result = self.loader.load_image(input_mode="folder", folder_path=str(self.shared), folder_order="sequential",
                                        unique_id="1", on_failure="skip")
        self.assertEqual((True, "ok") if allowed else (False, "folder_not_found"), result[4:6])
        if allowed:
            self.assertEqual("b.png", self.batch.load_batch_images(str(self.shared))[1])
            self.assertIs(True, self.mask.VALIDATE_INPUTS(image))
            self.mask.load_mask(image)
        else:
            with self.assertRaises(ValueError):
                self.batch.load_batch_images(str(self.shared))
            self.assertIsInstance(self.mask.VALIDATE_INPUTS(image), str)
            with self.assertRaises(ValueError):
                self.mask.load_mask(image)

    def test_listed_then_removed_without_a_restart(self):
        with self.assertLogs(level="WARNING"):
            self.assert_all_three(False)
        self.list_file.write_bytes(f"{self.shared}\n".encode("utf-8"))
        self.assert_all_three(True)
        self.list_file.write_bytes(b"")
        with self.assertLogs(level="WARNING"):
            self.assert_all_three(False)


if __name__ == "__main__":
    unittest.main()
