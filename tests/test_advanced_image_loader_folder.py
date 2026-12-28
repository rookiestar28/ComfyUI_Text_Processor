import base64
import builtins
import contextlib
import io
import logging
import math
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from image_folder_support import link_directory, make_folder_paths, use_modules

MODES = ("skip", "placeholder")


def _png(width):
    buffer = io.BytesIO()
    Image.new("RGB", (width, 2), (width % 256, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


def _entry(name, is_file=True):
    entry = mock.Mock()
    entry.name = name
    entry.is_file.return_value = is_file
    return entry


@contextlib.contextmanager
def _listing(entries):
    yield iter(entries)


class _FolderCase(unittest.TestCase):
    """Real folders below one temporary root: input, output, temp, a registered one and one outside."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stub, self.folders = make_folder_paths(self.root)
        self.input_dir = self.folders["input"]
        self.registered = self.root / "photos"
        self.outside = self.root / "outside"
        for folder in (self.registered, self.outside):
            folder.mkdir()
        (self.outside / "secret.png").write_bytes(_png(5))
        self.module, = use_modules(self, self.stub, "advanced_image_loader", registered=(self.registered,))
        self.node_class = self.module.AdvancedImageLoader
        self.node = self.node_class()

    def put(self, *names, folder="cats", width=3):
        base = self.input_dir / folder
        base.mkdir(parents=True, exist_ok=True)
        for name in names:
            (base / name).write_bytes(_png(width))
        return base

    def load(self, folder_path="cats", folder_order="sequential", folder_restart=0, unique_id="1",
             on_failure="skip"):
        return self.node.load_image(
            input_mode="folder", folder_path=folder_path, folder_order=folder_order,
            folder_restart=folder_restart, unique_id=unique_id, on_failure=on_failure,
        )

    def names(self, count, **options):
        """The filename outputs of successive loads, each of which must succeed."""
        names = []
        for _ in range(count):
            result = self.load(**options)
            self.assertEqual((True, "ok"), result[4:6])
            names.append(result[6])
        return names

    def assert_failure(self, status, filename="", **options):
        """Runs one load in both on_failure modes; each warns once, returns seven values and never raises."""
        for mode in MODES:
            with self.assertLogs(self.module.logger, logging.WARNING) as captured:
                result = self.load(on_failure=mode, **options)
            self.assertEqual([self.module._WARNINGS[status]], [record.getMessage() for record in captured.records])
            self.assertIsNone(captured.records[0].exc_info)
            self.assertEqual(7, len(result))
            self.assertEqual((False, status, filename), result[4:])
            if mode == "skip":
                self.assertEqual((None, None, 0, 0), result[:4])
            else:
                self.assertEqual((64, 64), result[2:4])


class FolderRandomOrderTests(_FolderCase):
    def test_every_round_holds_each_image_once(self):
        files = [f"{letter}.png" for letter in "abcde"]
        self.put(*files)
        names = self.names(30, folder_order="random")
        for start in range(0, 30, 5):
            self.assertEqual(files, sorted(names[start:start + 5]))
        for first, second in zip(names, names[1:]):
            self.assertNotEqual(first, second)

    def test_a_new_round_never_repeats_the_last_image(self):
        self.put("a.png", "b.png", "c.png")
        seen = [None]

        def prefer_the_last_one(candidates):
            return seen[-1] if seen[-1] in candidates else candidates[0]

        with mock.patch.object(self.module._RANDOM, "choice", side_effect=prefer_the_last_one):
            for _ in range(12):
                seen += self.names(1, folder_order="random")
        for first, second in zip(seen[1:], seen[2:]):
            self.assertNotEqual(first, second)

    def test_a_folder_with_one_image_gives_it_every_time(self):
        self.put("only.png")
        self.assertEqual(["only.png"] * 3, self.names(3, folder_order="random"))

    def test_files_added_and_deleted_during_a_round(self):
        folder = self.put("a.png", "b.png", "c.png")
        first = self.names(1, folder_order="random")[0]
        remaining = sorted({"a.png", "b.png", "c.png"} - {first})
        (folder / remaining[0]).unlink()
        self.put("d.png")
        self.assertEqual(sorted([remaining[1], "d.png"]), sorted(self.names(2, folder_order="random")))
        self.assertEqual(sorted([first, remaining[1], "d.png"]), sorted(self.names(3, folder_order="random")))

    def test_the_global_generator_is_neither_used_nor_changed(self):
        self.put(*[f"{number}.png" for number in range(8)])
        orders = set()
        for restart in range(12):
            random.seed(0)
            state = random.getstate()
            orders.add(tuple(self.names(8, folder_order="random", folder_restart=restart)))
            self.assertEqual(state, random.getstate())
        self.assertGreater(len(orders), 1)

    def test_a_broken_file_comes_once_per_round(self):
        folder = self.put("a.png", "b.png")
        (folder / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\nbroken")
        names = []
        with mock.patch.object(self.module.logger, "warning"):
            for _ in range(12):
                names.append(self.load(folder_order="random")[6])
        for start in range(0, 12, 3):
            self.assertEqual(["a.png", "b.png", "broken.png"], sorted(names[start:start + 3]))


class FolderSequentialOrderTests(_FolderCase):
    def test_numbers_compare_by_value_and_the_order_wraps(self):
        self.put("img10.png", "img2.png", "img1.png")
        self.assertEqual(["img1.png", "img2.png", "img10.png", "img1.png"], self.names(4))

    def test_case_is_ignored_and_ties_go_by_the_exact_name(self):
        self.put("b.png", "A.png", "c.png")
        self.assertEqual(["A.png", "b.png", "c.png"], self.names(3))
        entries = [_entry(name) for name in ("x01.png", "x1.png", "a.png", "A.png")]
        with mock.patch("os.scandir", side_effect=lambda _path: _listing(entries)):
            with mock.patch.object(self.module, "resolve_file", return_value=str(self.input_dir / "cats" / "b.png")):
                self.assertEqual(["A.png", "a.png", "x01.png", "x1.png"], self.names(4, unique_id="ties"))

    def test_names_of_other_scripts(self):
        self.put("貓2.png", "貓10.png", "apple.png", "Éclair.png")
        self.assertEqual(["apple.png", "Éclair.png", "貓2.png", "貓10.png"], self.names(4))

    def test_the_position_follows_the_name_not_a_count(self):
        folder = self.put("b.png", "d.png")
        self.assertEqual(["b.png"], self.names(1))
        self.put("a.png", "c.png")
        self.assertEqual(["c.png"], self.names(1))
        (folder / "c.png").unlink()
        self.assertEqual(["d.png", "a.png"], self.names(2))


class FolderProgressTests(_FolderCase):
    def test_nodes_folders_orders_and_restarts_keep_their_own_position(self):
        self.put("a.png", "b.png")
        self.put("a.png", "b.png", folder="dogs")
        self.assertEqual(["a.png"], self.names(1))
        self.assertEqual(["a.png"], self.names(1, unique_id="2"))
        self.assertEqual(["a.png"], self.names(1, folder_path="dogs"))
        self.names(1, folder_order="random")
        self.assertEqual(["a.png"], self.names(1, folder_restart=1))
        self.assertEqual(["b.png"], self.names(1))

    def test_the_same_folder_by_another_spelling_is_one_position(self):
        self.put("a.png", "b.png")
        self.assertEqual(["a.png"], self.names(1))
        self.assertEqual(["b.png"], self.names(1, folder_path=str(self.input_dir / "cats")))

    def test_equal_node_ids_share_one_position(self):
        # A named limit: ComfyUI gives a node no identity of its workflow.
        self.put("a.png", "b.png")
        other = self.node_class()
        self.assertEqual("a.png", self.load()[6])
        self.assertEqual("b.png", other.load_image(input_mode="folder", folder_path="cats",
                                                   folder_order="sequential", unique_id="1")[6])

    def test_the_least_recently_used_position_is_dropped_first(self):
        # Three files, so that a kept position (c) differs from a new one (a).
        self.put("a.png", "b.png", "c.png")
        with mock.patch.object(self.module, "_MAX_PROGRESS", 2):
            self.names(1, unique_id="1")
            self.names(1, unique_id="2")
            self.assertEqual(["b.png"], self.names(1, unique_id="1"))
            self.names(1, unique_id="3")  # drops node 2, not the older but used node 1
            self.assertEqual(["c.png"], self.names(1, unique_id="1"))
            self.assertEqual(["a.png"], self.names(1, unique_id="2"))
            self.assertEqual(2, len(self.node_class._progress))

    def test_change_detection_advances_nothing(self):
        self.put("a.png", "b.png")
        for _ in range(3):
            self.node_class.IS_CHANGED("folder", "", "", "skip", "cats", "sequential", 0, "1")
        self.assertEqual(["a.png"], self.names(1))

    def test_clear_state_starts_over(self):
        self.put("a.png", "b.png")
        self.names(1)
        self.node_class.clear_state()
        self.assertEqual(["a.png"], self.names(1))

    def test_a_listing_that_fails_or_is_empty_keeps_the_position(self):
        self.put("a.png", "b.png", "c.png")
        self.assertEqual(["a.png"], self.names(1))

        def fails_at_once(_path):
            raise PermissionError("denied")

        @contextlib.contextmanager
        def fails_half_way(_path):
            def entries():
                yield _entry("c.png")
                raise OSError("network name is no longer available")

            yield entries()

        for failing in (fails_at_once, fails_half_way):
            with self.subTest(failing=failing.__name__):
                with mock.patch("os.scandir", side_effect=failing):
                    self.assert_failure("folder_not_found")
        with mock.patch("os.scandir", side_effect=lambda _path: _listing([])):
            self.assert_failure("no_images")
        self.assertEqual(["b.png"], self.names(1))

    def test_the_lock_is_free_while_listing_checking_and_decoding(self):
        self.put("a.png")
        held = []

        def watched(function):
            def spy(*args, **kwargs):
                held.append((function.__name__, self.node_class._progress_lock.locked()))
                return function(*args, **kwargs)

            return spy

        with mock.patch("os.scandir", watched(os.scandir)):
            with mock.patch.object(self.module, "resolve_folder", watched(self.module.resolve_folder)):
                with mock.patch.object(self.module, "resolve_file", watched(self.module.resolve_file)):
                    with mock.patch.object(self.module, "_pixels_from_bytes", watched(self.module._pixels_from_bytes)):
                        self.names(1)
        self.assertEqual(
            {"scandir", "resolve_folder", "resolve_file", "_pixels_from_bytes"}, {name for name, _ in held}
        )
        self.assertEqual([], [name for name, locked in held if locked])


class FolderContainmentTests(_FolderCase):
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
            (os, "stat"), (os, "lstat"), (os, "scandir"), (builtins, "open"),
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

    def test_folders_in_every_allowed_place_load(self):
        for folder in ("input", "output", "temp"):
            (self.folders[folder] / "set").mkdir()
            (self.folders[folder] / "set" / f"{folder}.png").write_bytes(_png(3))
        (self.registered / "registered.png").write_bytes(_png(3))
        self.put("dot.png", folder=".")
        cases = {
            "set": "input.png",
            "set [input]": "input.png",
            "set [output]": "output.png",
            "set [temp]": "temp.png",
            str(self.registered): "registered.png",
            f' "{self.registered}" ': "registered.png",
            ".": "dot.png",
        }
        for number, (folder_path, expected) in enumerate(cases.items()):
            with self.subTest(folder_path=folder_path):
                self.assertEqual([expected], self.names(1, folder_path=folder_path, unique_id=str(number)))

    def test_an_outside_or_network_name_reaches_no_file_system_call(self):
        for folder_path in (str(self.outside), "\\\\host.invalid\\share\\cats", "//host.invalid/share/cats"):
            with self.subTest(folder_path=folder_path):
                with self.file_system_calls() as seen:
                    self.assert_failure("folder_not_found", folder_path=folder_path)
                self.assertFalse([path for path in seen if "outside" in path or "host.invalid" in path])

    def test_escaping_missing_and_unlisted_folders_give_one_answer(self):
        self.put("a.png")
        for folder_path in ("..", "../outside", "cats/../..", "gone", "cats/a.png", "[output]", "../outside [temp]"):
            with self.subTest(folder_path=folder_path):
                self.assert_failure("folder_not_found", folder_path=folder_path)

    def test_a_folder_link_that_leads_out_is_refused(self):
        try:
            link_directory(self.outside, self.input_dir / "link")
        except OSError as error:
            self.skipTest(f"directory links cannot be created here: {type(error).__name__}")
        self.assertTrue((self.input_dir / "link" / "secret.png").is_file())
        self.assert_failure("folder_not_found", folder_path="link")

    def test_a_linked_file_that_leads_out_is_refused(self):
        folder = self.put()
        try:
            os.symlink(self.outside / "secret.png", folder / "linked.png")
        except OSError as error:
            self.skipTest(f"file links cannot be created here: {type(error).__name__}")
        self.assert_failure("file_not_found")

    def test_a_chosen_file_that_the_check_refuses_is_not_read(self):
        self.put("a.png")
        with mock.patch.object(self.module, "resolve_file", side_effect=self.module.FolderRefused):
            self.assert_failure("file_not_found")

    def test_the_path_that_the_check_returns_is_the_one_opened(self):
        self.put("a.png", width=3)
        checked = self.put("other.png", folder="checked", width=9) / "other.png"
        with mock.patch.object(self.module, "resolve_file", return_value=str(checked)) as resolve:
            result = self.load()
        self.assertEqual((9, 2, True, "ok", "a.png"), result[2:])
        self.assertEqual(str(self.input_dir / "cats" / "a.png"), resolve.call_args.args[0])


class FolderFileNameTests(_FolderCase):
    def test_a_name_that_cannot_be_encoded_is_not_listed(self):
        folder = self.put("ok.png")
        entries = [_entry("bad\udc80.png"), _entry("ok.png")]
        with mock.patch("os.scandir", side_effect=lambda _path: _listing(entries)):
            self.assertEqual(["ok.png", "ok.png"], self.names(2))
        self.assertTrue((folder / "ok.png").is_file())

    def test_only_image_files_of_the_top_level_are_taken(self):
        folder = self.put("a.png", "b.JPG", "notes.txt")
        (folder / "nested").mkdir()
        (folder / "nested" / "c.png").write_bytes(_png(3))
        (folder / "folder.png").mkdir()
        self.assertEqual(["a.png", "b.JPG", "a.png"], self.names(3))

    def test_the_name_stays_for_a_broken_and_a_too_large_file(self):
        folder = self.put()
        (folder / "broken.png").write_bytes(b"broken")
        self.assert_failure("invalid_image", filename="broken.png")
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", 3):
            self.assert_failure("too_large", filename="broken.png")

    def test_a_vanished_file_has_no_name(self):
        folder = self.put("a.png")
        choose = self.module._choose

        def vanishing(*args):
            chosen = choose(*args)
            (folder / chosen[0]).unlink()
            return chosen

        for mode in MODES:
            (folder / "a.png").write_bytes(_png(3))
            with mock.patch.object(self.module, "_choose", vanishing):
                with self.assertLogs(self.module.logger, logging.WARNING):
                    result = self.load(on_failure=mode)
            self.assertEqual((False, "file_not_found", ""), result[4:])

    def test_a_file_that_cannot_be_read_has_no_name(self):
        # It passed the check and failed at the read: locked, or gone in between.
        self.put("a.png")
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assert_failure("file_not_found")

    def test_the_name_in_upload_and_base64_mode(self):
        self.put("deep.png", folder="nested")
        path = self.input_dir / "nested" / "deep.png"
        for image in ("nested/deep.png", "nested/deep.png [input]"):
            self.assertEqual((True, "ok", "deep.png"), self.node.load_image("upload", image)[4:])
        with mock.patch.object(self.module, "_find_upload", return_value=str(path)):
            self.assertEqual("link.png", self.node.load_image("upload", "nested/link.png")[6])
        text = base64.b64encode(_png(3)).decode("ascii")
        self.assertEqual((True, "ok", ""), self.node.load_image("base64", "nested/deep.png", text)[4:])
        (self.input_dir / "broken.png").write_bytes(b"broken")
        with self.assertLogs(self.module.logger, logging.WARNING):
            self.assertEqual("broken.png", self.node.load_image("upload", "broken.png")[6])
            self.assertEqual("", self.node.load_image("upload", "gone.png")[6])
            self.assertEqual("", self.node.load_image("upload", "../a.png")[6])
            self.assertEqual("", self.node.load_image("upload", "")[6])


class FolderFailureTests(_FolderCase):
    def test_empty_path_and_folder_without_images(self):
        for folder_path in ("", "   ", None):
            with self.subTest(folder_path=folder_path):
                self.assert_failure("empty", folder_path=folder_path)
        self.put("notes.txt")
        self.assert_failure("no_images")

    def test_odd_values_never_raise(self):
        self.put("a.png")
        odd = (None, -1, 1.5, float("inf"), True, [], ["cats"], {}, b"cats", "\ud800", "a\0b", "a" * 5000, object())
        for value in odd:
            for name in ("folder_path", "folder_order", "folder_restart", "unique_id"):
                with self.subTest(name=name, value=str(value)[:20]):
                    with mock.patch.object(self.module.logger, "warning"):
                        result = self.load(**{name: value})
                    self.assertEqual(7, len(result))
                    self.assertIn(result[5], {"ok", "empty", "error", "folder_not_found"})

    def test_interrupts_pass(self):
        self.put("a.png")
        with mock.patch("os.scandir", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.load()

    def test_warnings_hold_no_path_or_name(self):
        folder = self.put()
        (folder / "CANARY-51d0c7.png").write_bytes(b"broken")
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            self.load()
            self.load(folder_path="CANARY-51d0c7")
        for record in captured.records:
            self.assertNotIn("CANARY", record.getMessage())
            self.assertNotIn(str(self.root), record.getMessage())


class FolderChangeTests(_FolderCase):
    def test_folder_mode_runs_again_on_every_prompt(self):
        first, second = (
            self.node_class.IS_CHANGED("folder", "", "", "skip", "cats", "random", 0, "1") for _ in range(2)
        )
        self.assertTrue(math.isnan(first) and math.isnan(second))
        # ComfyUI compares these inside containers, where one and the same object counts as equal.
        self.assertIsNot(first, second)
        self.assertIsNot(first, math.nan)

    def test_the_other_modes_keep_their_values_with_the_new_inputs(self):
        (self.input_dir / "a.png").write_bytes(_png(3))
        full = {"folder_path": "image", "folder_order": "random", "folder_restart": 0, "unique_id": "1"}
        upload = self.node_class.IS_CHANGED("upload", "a.png", "", "skip")
        self.assertEqual(upload, self.node_class.IS_CHANGED("upload", "a.png", "", "skip", **full))
        self.assertEqual("base64", self.node_class.IS_CHANGED("base64", "a.png", "AAAA", "skip", **full))

    def test_values_saved_before_the_folder_inputs_give_the_old_results(self):
        (self.input_dir / "a.png").write_bytes(_png(7))
        text = base64.b64encode(_png(8)).decode("ascii")
        upload = self.node.load_image("upload", "a.png", "", "skip", "image")
        decoded = self.node.load_image("base64", "a.png", text, "skip", "image")
        self.assertEqual((7, 2, True, "ok", "a.png"), upload[2:])
        self.assertEqual((8, 2, True, "ok", ""), decoded[2:])
        self.assertEqual({}, dict(self.node_class._progress))


if __name__ == "__main__":
    unittest.main()
