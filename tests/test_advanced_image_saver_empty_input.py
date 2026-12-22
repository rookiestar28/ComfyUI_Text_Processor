import inspect
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import torch


if "folder_paths" not in sys.modules:
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_output_directory = lambda: tempfile.gettempdir()
    sys.modules["folder_paths"] = folder_paths

from advanced_image_saver import AdvancedImageSaver


LOGGER_NAME = "advanced_image_saver"
EMPTY_WARNING = "[Advanced Image Saver] images input is empty; nothing was saved."
SKIPPED = {
    "ui": {"images": [], "files": [], "scores": [], "filtered_scores": []},
    "result": (None, [], []),
}


class AdvancedImageSaverEmptyInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output_dir = Path(tmp.name) / "output"
        self.node = AdvancedImageSaver()
        self.node.output_dir = str(self.output_dir)

    def save(self, images, **overrides):
        kwargs = {"output_path": "nested", "metadata_mode": "none", "extension": "png"}
        kwargs.update(overrides)
        with mock.patch("builtins.print"):
            return self.node.save_images(images, **kwargs)

    def assert_skips_with_one_warning(self, **overrides):
        with self.assertLogs(LOGGER_NAME, level="WARNING") as logs:
            result = self.save(None, **overrides)
        self.assertEqual(SKIPPED, result)
        self.assertEqual([EMPTY_WARNING], [record.getMessage() for record in logs.records])
        self.assertFalse(self.output_dir.exists())

    def test_skip_saves_nothing_and_warns_once(self):
        self.assert_skips_with_one_warning(on_empty_image="skip")

    def test_skip_never_loads_the_aesthetic_model(self):
        with mock.patch.object(self.node, "load_predictor") as load_predictor:
            self.assert_skips_with_one_warning(
                on_empty_image="skip",
                calculate_aesthetic_score="true",
                allow_aesthetic_remote_code="true",
            )
        load_predictor.assert_not_called()

    def test_omitted_option_behaves_as_the_widget_default(self):
        widget_default = AdvancedImageSaver.INPUT_TYPES()["optional"]["on_empty_image"][1]["default"]
        signature = inspect.signature(AdvancedImageSaver.save_images)
        self.assertEqual("skip", widget_default)
        self.assertEqual(widget_default, signature.parameters["on_empty_image"].default)
        self.assert_skips_with_one_warning()

    def test_error_mode_keeps_the_current_error(self):
        for mode in ("error", "Skip", "unknown", None, 1):
            with self.subTest(mode=mode), self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                with self.assertRaisesRegex(TypeError, "'NoneType' object is not iterable"):
                    self.save(None, on_empty_image=mode)

    def test_skip_never_applies_to_malformed_values(self):
        for mode in ("skip", "error"):
            with self.subTest(mode=mode), self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                with self.assertRaisesRegex(TypeError, "'int' object is not iterable"):
                    self.save(1, on_empty_image=mode)
                filtered, files, scores = self.save(torch.zeros((0, 2, 2, 3)), on_empty_image=mode)["result"]
                self.assertEqual((0, 1, 1, 3), tuple(filtered.shape))
                self.assertEqual(([], []), (files, scores))

    def test_a_threshold_that_filters_every_image_still_outputs_an_empty_batch(self):
        with self.assertNoLogs(LOGGER_NAME, level="WARNING"):
            result = self.save(
                torch.zeros((1, 2, 2, 3)),
                aesthetic_score="1.0",
                aesthetic_threshold=5.0,
                on_empty_image="skip",
            )
        self.assertEqual((0, 1, 1, 3), tuple(result["result"][0].shape))

    def test_images_are_saved_the_same_way_in_every_mode(self):
        images = torch.rand((2, 3, 4, 3), dtype=torch.float32)
        for mode in ({"on_empty_image": "skip"}, {"on_empty_image": "error"}, {}):
            with self.subTest(mode=mode), self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                filtered, files, scores = self.save(images, overwrite_mode="false", **mode)["result"]
                self.assertTrue(torch.equal(images, filtered))
                self.assertEqual(2, len(files))
                self.assertTrue(all(Path(name).is_file() for name in files))
                self.assertEqual(["N/A", "N/A"], scores)

    def test_option_is_the_last_input(self):
        input_types = AdvancedImageSaver.INPUT_TYPES()
        self.assertEqual(["aesthetic_score", "on_empty_image"], list(input_types["optional"]))
        self.assertNotIn("on_empty_image", input_types["required"])
        choices, options = input_types["optional"]["on_empty_image"]
        self.assertEqual(["skip", "error"], list(choices))
        self.assertTrue(options["tooltip"].strip())
        self.assertEqual(("IMAGE", "STRING", "STRING"), AdvancedImageSaver.RETURN_TYPES)
        self.assertEqual(("filtered_images", "files", "scores"), AdvancedImageSaver.RETURN_NAMES)


if __name__ == "__main__":
    unittest.main()
