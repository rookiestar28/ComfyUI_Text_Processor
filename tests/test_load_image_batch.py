import inspect
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import torch
from PIL import Image

from image_folder_support import link_directory, make_folder_paths, use_modules


def _save_image(path: Path, color, mode="RGB", size=(2, 3)):
    image = Image.new(mode, size, color)
    image.save(path)
    return path


class LoadImageBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "photos"
        self.root.mkdir()
        stub, _folders = make_folder_paths(tmp.name)
        module, = use_modules(self, stub, "load_image_batch", registered=[self.root])
        self.node_class = module.LoadImageBatch
        self.node = self.node_class()

    def test_single_image_loads_indexed_file_as_rgb_tensor_and_filename(self):
        _save_image(self.root / "b.png", (20, 30, 40))
        _save_image(self.root / "a.png", (100, 110, 120))

        image, filename = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            index=1,
            mode="single_image",
            allow_RGBA_output="false",
        )

        self.assertEqual(filename, "b.png")
        self.assertEqual(tuple(image.shape), (1, 3, 2, 3))
        self.assertEqual(image.dtype, torch.float32)
        self.assertAlmostEqual(float(image[0, 0, 0, 0]), 20 / 255.0)

    def test_windows_forward_slash_unicode_path_and_nested_pattern_load(self):
        nested = self.root / "中文 path" / "nested"
        nested.mkdir(parents=True)
        _save_image(nested / "sample.png", (11, 22, 33))

        image, filename = self.node.load_batch_images(
            path=nested.parent.as_posix(),
            pattern="nested/*.png",
            mode="single_image",
        )

        self.assertEqual(filename, "sample.png")
        self.assertEqual(tuple(image.shape), (1, 3, 2, 3))

    def test_filename_extension_can_be_removed(self):
        _save_image(self.root / "sample.png", (1, 2, 3))

        _image, filename = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="single_image",
            filename_text_extension="false",
        )

        self.assertEqual(filename, "sample")

    def test_rgba_output_can_be_preserved_or_converted_to_rgb(self):
        _save_image(self.root / "alpha.png", (1, 2, 3, 128), mode="RGBA")

        rgba, _ = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="single_image",
            allow_RGBA_output="true",
        )
        rgb, _ = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="single_image",
            allow_RGBA_output="false",
        )

        self.assertEqual(tuple(rgba.shape), (1, 3, 2, 4))
        self.assertEqual(tuple(rgb.shape), (1, 3, 2, 3))

    def test_incremental_mode_advances_by_label_and_resets_when_pattern_changes(self):
        _save_image(self.root / "a.png", (10, 0, 0))
        _save_image(self.root / "b.png", (20, 0, 0))
        _save_image(self.root / "c.jpg", (30, 0, 0))

        _first, first_name = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="incremental_image",
            label="batch-a",
        )
        _second, second_name = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="incremental_image",
            label="batch-a",
        )
        _reset, reset_name = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.jpg",
            mode="incremental_image",
            label="batch-a",
        )

        self.assertEqual((first_name, second_name, reset_name), ("a.png", "b.png", "c.jpg"))

    def test_random_mode_is_deterministic_for_seed(self):
        for name, color in [("a.png", (10, 0, 0)), ("b.png", (20, 0, 0)), ("c.png", (30, 0, 0))]:
            _save_image(self.root / name, color)

        _image_a, filename_a = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="random",
            seed=123,
        )
        _image_b, filename_b = self.node.load_batch_images(
            path=str(self.root),
            pattern="*.png",
            mode="random",
            seed=123,
        )

        self.assertEqual(filename_a, filename_b)

    def test_missing_path_empty_matches_and_invalid_index_raise_without_none_image(self):
        with self.assertRaisesRegex(ValueError, "does not exist"):
            self.node.load_batch_images(path=str(self.root / "missing"), pattern="*.png")

        with self.assertRaisesRegex(ValueError, "No images found"):
            self.node.load_batch_images(path=str(self.root), pattern="*.png")

        _save_image(self.root / "a.png", (1, 2, 3))
        with self.assertRaisesRegex(ValueError, "Invalid image index"):
            self.node.load_batch_images(path=str(self.root), pattern="*.png", index=5)

    def test_pattern_cannot_escape_selected_directory(self):
        outside = self.root.parent / "outside.png"
        _save_image(outside, (200, 0, 0))

        with self.assertRaisesRegex(ValueError, "Unsafe image pattern"):
            self.node.load_batch_images(path=str(self.root), pattern="../outside.png")

    def test_invalid_image_file_raises_clear_error(self):
        bad_path = self.root / "bad.png"
        bad_path.write_text("not an image", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "Failed to load image"):
            self.node.load_batch_images(path=str(self.root), pattern="*.png")

    def test_validate_inputs_accepts_valid_static_image_match(self):
        _save_image(self.root / "a.png", (1, 2, 3))

        result = self.node_class.VALIDATE_INPUTS(
            path=str(self.root),
            pattern="*.png",
            index=0,
            mode="single_image",
        )

        self.assertTrue(result)

    def test_validate_inputs_delegates_unrequested_fields_to_host(self):
        input_types = self.node_class.INPUT_TYPES()
        available_inputs = {
            input_name
            for group_name in ("required", "optional")
            for input_name in input_types.get(group_name, {})
        }
        parameters = inspect.signature(self.node_class.VALIDATE_INPUTS).parameters
        has_var_keyword = any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        explicit_inputs = {
            parameter.name
            for parameter in parameters.values()
            if parameter.kind is not inspect.Parameter.VAR_KEYWORD
        }
        custom_validated = (
            available_inputs
            if has_var_keyword
            else available_inputs & explicit_inputs
        )
        default_validated = available_inputs - custom_validated

        self.assertFalse(
            has_var_keyword,
            "VAR_KEYWORD claims every available input and bypasses ComfyUI default validation",
        )
        self.assertEqual({"path", "pattern", "index", "mode"}, custom_validated)
        self.assertEqual(
            {"seed", "label", "allow_RGBA_output", "filename_text_extension"},
            default_validated,
        )

    def test_validate_inputs_reports_missing_empty_unsafe_and_index_errors(self):
        missing = self.node_class.VALIDATE_INPUTS(path=str(self.root / "missing"), pattern="*.png")
        self.assertIsInstance(missing, str)
        self.assertIn("does not exist", missing)

        empty = self.node_class.VALIDATE_INPUTS(path=str(self.root), pattern="*.png")
        self.assertIsInstance(empty, str)
        self.assertIn("No images found", empty)

        unsafe = self.node_class.VALIDATE_INPUTS(path=str(self.root), pattern="../*.png")
        self.assertIsInstance(unsafe, str)
        self.assertIn("Unsafe image pattern", unsafe)

        _save_image(self.root / "a.png", (1, 2, 3))
        invalid_index = self.node_class.VALIDATE_INPUTS(
            path=str(self.root),
            pattern="*.png",
            index=5,
            mode="single_image",
        )
        self.assertIsInstance(invalid_index, str)
        self.assertIn("Invalid image index", invalid_index)

    def test_validate_inputs_does_not_advance_incremental_state(self):
        _save_image(self.root / "a.png", (1, 2, 3))
        _save_image(self.root / "b.png", (4, 5, 6))

        result = self.node_class.VALIDATE_INPUTS(
            path=str(self.root),
            pattern="*.png",
            mode="incremental_image",
        )

        self.assertTrue(result)
        self.assertEqual({}, self.node_class._incremental_state)

    def is_changed(self, **changes):
        values = dict(mode="single_image", seed=0, index=0, label="Batch 001", path=str(self.root), pattern="*",
                      allow_RGBA_output="false", filename_text_extension="true")
        values.update(changes)
        return self.node_class.IS_CHANGED(**values)

    def test_incremental_mode_runs_on_every_prompt(self):
        first, second = self.is_changed(mode="incremental_image"), self.is_changed(mode="incremental_image")

        self.assertTrue(math.isnan(first) and math.isnan(second))
        # Core compares cache keys inside containers, where the same object is equal even when it is NaN.
        self.assertIsNot(first, second)
        self.assertNotEqual([first], [second])

    def test_a_linked_mode_runs_on_every_prompt(self):
        self.assertTrue(math.isnan(self.is_changed(mode=None)))

    def test_single_and_random_mode_keep_the_cache(self):
        answers = [
            self.is_changed(),
            self.is_changed(mode="random", seed=7),
            self.is_changed(path=str(self.root / "absent"), index=9),
            self.is_changed(path=None, pattern=None, index=None, label=None, seed=None),
        ]

        self.assertEqual(1, len(set(answers)), answers)
        self.assertEqual(answers[0], answers[0])

    def test_is_changed_names_every_input_with_a_default(self):
        schema = self.node_class.INPUT_TYPES()
        parameters = inspect.signature(self.node_class.IS_CHANGED).parameters

        self.assertEqual({*schema["required"], *schema["optional"]}, set(parameters))
        for name, parameter in parameters.items():
            with self.subTest(name=name):
                self.assertIsNot(inspect.Parameter.empty, parameter.default)
                self.assertNotIn(parameter.kind, (parameter.VAR_KEYWORD, parameter.VAR_POSITIONAL))

    def test_is_changed_reads_nothing_and_advances_nothing(self):
        _save_image(self.root / "a.png", (255, 0, 0))
        _save_image(self.root / "b.png", (0, 255, 0))
        first = self.node.load_batch_images(path=str(self.root), mode="incremental_image")[1]
        before = dict(self.node_class._incremental_state)

        with mock.patch("glob.glob", side_effect=AssertionError("listed")):
            self.is_changed(mode="incremental_image")

        self.assertEqual(before, self.node_class._incremental_state)
        second = self.node.load_batch_images(path=str(self.root), mode="incremental_image")[1]
        self.assertEqual(("a.png", "b.png"), (first, second))

    def test_validation_passes_linked_inputs_to_the_node(self):
        _save_image(self.root / "a.png", (255, 0, 0))

        for values in (
            dict(path=None),
            dict(path=str(self.root), pattern=None),
            dict(path=str(self.root), index=None),
            dict(path=str(self.root), mode=None, index=99),
            dict(path=None, pattern=None, index=None, mode=None),
        ):
            with self.subTest(values=values):
                self.assertIs(True, self.node_class.VALIDATE_INPUTS(**values))

    def test_a_linked_index_still_checks_the_folder(self):
        self.assertIn("does not exist", self.node_class.VALIDATE_INPUTS(path=str(self.root / "absent"), index=None))
        self.assertIn("No images found", self.node_class.VALIDATE_INPUTS(path=str(self.root), index=None))


class LoadImageBatchBoundaryTests(unittest.TestCase):
    """The node reads only inside ComfyUI's folders and the registered ones."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stub, self.folders = make_folder_paths(self.root)
        self.registered = self.root / "registered"
        self.outside = self.root / "outside"
        self.registered.mkdir()
        self.outside.mkdir()
        _save_image(self.outside / "secret.png", (200, 0, 0))
        module, = use_modules(self, self.stub, "load_image_batch", registered=[self.registered])
        self.node_class = module.LoadImageBatch
        self.node = self.node_class()

    def names(self, path, pattern="*"):
        """Every file name the node would choose from, in its order."""
        found = []
        index = 0
        while self.node_class.VALIDATE_INPUTS(path=str(path), pattern=pattern, index=index) is True:
            found.append(self.node.load_batch_images(path=str(path), pattern=pattern, index=index)[1])
            index += 1
        return found

    def assert_refused(self, path, pattern="*"):
        answer = self.node_class.VALIDATE_INPUTS(path=str(path), pattern=pattern)
        self.assertIsInstance(answer, str)
        self.assertIn("outside the allowed folders", answer)
        with self.assertRaisesRegex(ValueError, "outside the allowed folders"):
            self.node.load_batch_images(path=str(path), pattern=pattern)

    def test_a_folder_outside_the_allowed_ones_is_refused(self):
        self.assert_refused(self.outside)

    def test_each_comfyui_folder_and_a_registered_one_are_read(self):
        for folder in (*self.folders.values(), self.registered):
            with self.subTest(folder=folder.name):
                _save_image(folder / "a.png", (1, 2, 3))
                self.assertEqual(["a.png"], self.names(folder))

    def test_relative_names_and_suffixes_reach_the_comfyui_folders(self):
        for name, folder in self.folders.items():
            (folder / "cats").mkdir()
            _save_image(folder / "cats" / f"{name}.png", (1, 2, 3))

        self.assertEqual(["input.png"], self.names("cats"))
        for name in self.folders:
            with self.subTest(name=name):
                self.assertEqual([f"{name}.png"], self.names(f"cats [{name}]"))

    def test_a_relative_name_from_the_working_directory_is_kept(self):
        cats = self.folders["input"] / "cats"
        cats.mkdir()
        _save_image(cats / "a.png", (1, 2, 3))

        with mock.patch("os.getcwd", return_value=str(self.root)):
            self.assertEqual(["a.png"], self.names("input/cats"))

    def test_a_relative_name_outside_from_the_working_directory_falls_back_to_input(self):
        # Named breaking case: the old folder is not looked at, so it cannot be probed.
        for folder, file_name in ((self.root / "cats", "old.png"), (self.folders["input"] / "cats", "new.png")):
            folder.mkdir()
            _save_image(folder / file_name, (1, 2, 3))

        with mock.patch("os.getcwd", return_value=str(self.root)):
            self.assertEqual(["new.png"], self.names("cats"))

    def test_a_link_out_of_the_folder_is_not_followed(self):
        _save_image(self.registered / "a.png", (1, 2, 3))
        link_directory(self.outside, self.registered / "out")

        self.assertEqual(["a.png"], self.names(self.registered, "**/*.png"))
        self.assertEqual(["a.png"], self.names(self.registered, "**/*"))
        self.assert_refused(self.registered / "out")

    def test_a_pattern_match_behind_a_link_is_dropped(self):
        link_directory(self.outside, self.registered / "out")

        answer = self.node_class.VALIDATE_INPUTS(path=str(self.registered), pattern="out/*.png")
        self.assertIn("No images found", answer)

    @unittest.skipUnless(os.name == "nt", "Windows drops the trailing space of a path part")
    def test_a_pattern_part_that_windows_shortens_cannot_lead_out(self):
        answer = self.node_class.VALIDATE_INPUTS(path=str(self.registered), pattern=".. /outside/*.png")
        self.assertIsInstance(answer, str)
        with self.assertRaises(ValueError):
            self.node.load_batch_images(path=str(self.registered), pattern=".. /outside/*.png")

    def test_refused_and_missing_folders_give_the_same_text(self):
        def message(path):
            answer = self.node_class.VALIDATE_INPUTS(path=path)
            with self.assertRaises(ValueError) as caught:
                self.node.load_batch_images(path=path)
            self.assertEqual(answer, str(caught.exception))
            return answer.replace(repr(path), "PATH")

        refused = message(str(self.outside))
        self.assertNotIn("TEXT_PROCESSOR_IMAGE_FOLDERS", refused)
        self.assertIn("image_folders.txt", refused)
        self.assertIn("does not exist", refused)
        for path in (str(self.root / "absent"), str(self.registered / "absent"), "absent", "../outside", ""):
            with self.subTest(path=path):
                self.assertEqual(refused, message(path))

    def test_errors_repeat_the_workflow_text_and_not_the_resolved_path(self):
        empty = self.folders["input"] / "empty"
        empty.mkdir()
        (self.folders["input"] / "bad").mkdir()
        (self.folders["input"] / "bad" / "broken.png").write_text("not an image", encoding="utf-8")

        self.assertNotIn(str(self.root), self.node_class.VALIDATE_INPUTS(path="empty"))
        with self.assertRaisesRegex(ValueError, "Failed to load image") as caught:
            self.node.load_batch_images(path="bad")
        self.assertNotIn(str(self.root), str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)

    def test_a_linked_path_outside_is_refused_when_the_node_runs(self):
        self.assertIs(True, self.node_class.VALIDATE_INPUTS(path=None))

        with self.assertRaisesRegex(ValueError, "outside the allowed folders"):
            self.node.load_batch_images(path=str(self.outside))

    def test_the_incremental_position_follows_the_resolved_folder(self):
        for file_name in ("a.png", "b.png"):
            _save_image(self.registered / file_name, (1, 2, 3))

        first = self.node.load_batch_images(path=str(self.registered), mode="incremental_image")[1]
        second = self.node.load_batch_images(path=f"{self.registered}{os.sep}.", mode="incremental_image")[1]

        self.assertEqual(("a.png", "b.png"), (first, second))


if __name__ == "__main__":
    unittest.main()
