import inspect
import sys
import tempfile
import types
import unittest
from pathlib import Path

import torch


def _install_folder_paths_stub(tmp_path):
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.base_path = str(tmp_path)
    folder_paths.get_output_directory = lambda: str(tmp_path / "output")
    folder_paths.get_input_directory = lambda: str(tmp_path / "input")
    folder_paths.get_filename_list = lambda _category: []
    folder_paths.get_annotated_filepath = lambda name: str(tmp_path / "input" / name)

    def get_save_image_path(filename_prefix, output_dir, _width, _height):
        return output_dir, filename_prefix, 1, "", filename_prefix

    folder_paths.get_save_image_path = get_save_image_path
    previous = sys.modules.get("folder_paths")
    sys.modules["folder_paths"] = folder_paths
    return previous


def _restore_folder_paths(previous):
    if previous is None:
        sys.modules.pop("folder_paths", None)
    else:
        sys.modules["folder_paths"] = previous


def _load_node_class(tmp_path):
    repo_dir = Path(__file__).resolve().parents[1]
    package_parent = repo_dir.parent
    previous_folder_paths = _install_folder_paths_stub(tmp_path)
    sys.path.insert(0, str(package_parent))
    try:
        sys.modules.pop("ComfyUI_Text_Processor.add_text_to_image", None)
        module = __import__(
            "ComfyUI_Text_Processor.add_text_to_image",
            fromlist=["AddTextToImage"],
        )
        return module.AddTextToImage, previous_folder_paths, package_parent
    except Exception:
        _restore_folder_paths(previous_folder_paths)
        try:
            sys.path.remove(str(package_parent))
        except ValueError:
            pass
        raise


class AddTextToImageRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.AddTextToImage, self.previous_folder_paths, self.package_parent = _load_node_class(self.tmp_path)
        self.node = self.AddTextToImage()

    def tearDown(self):
        _restore_folder_paths(self.previous_folder_paths)
        try:
            sys.path.remove(str(self.package_parent))
        except ValueError:
            pass
        self.tmp.cleanup()

    def test_empty_label_returns_original_image_tensor(self):
        image = torch.full((1, 4, 4, 3), 0.25, dtype=torch.float32)

        output, = self.node._execute_draw_on_batch_single(
            image=image,
            font_name=next(iter(self.AddTextToImage.fonts.keys())),
            text_position="bottom_center",
            background_mode="text_box",
            font_size=12,
            margin=1,
            line_spacing=1,
            text_color_hex="#ffffff",
            background_color_hex="#00000080",
            background_padding=1,
            auto_adapt=True,
            min_font_size=4,
            label_text="   ",
        )

        self.assertTrue(torch.equal(output, image))

    def test_unavailable_non_legacy_font_returns_original_image(self):
        image = torch.full((1, 4, 4, 3), 0.5, dtype=torch.float32)

        output, = self.node._execute_draw_on_batch_single(
            image=image,
            font_name="Definitely Missing Font",
            text_position="bottom_center",
            background_mode="text_box",
            font_size=12,
            margin=1,
            line_spacing=1,
            text_color_hex="#ffffff",
            background_color_hex="#00000080",
            background_padding=1,
            auto_adapt=True,
            min_font_size=4,
            label_text="caption",
        )

        self.assertTrue(torch.equal(output, image))

    def test_legacy_aileron_font_name_falls_back_to_available_font(self):
        image = torch.zeros((1, 16, 16, 3), dtype=torch.float32)

        output, = self.node._execute_draw_on_batch_single(
            image=image,
            font_name="Aileron_Regular",
            text_position="center_center",
            background_mode="text_box",
            font_size=10,
            margin=2,
            line_spacing=1,
            text_color_hex="#ffffff",
            background_color_hex="#000000ff",
            background_padding=1,
            auto_adapt=True,
            min_font_size=4,
            label_text="A",
        )

        self.assertEqual(tuple(output.shape), (1, 16, 16, 3))
        self.assertEqual(output.dtype, torch.float32)
        self.assertFalse(torch.equal(output, image))

    def test_cjk_and_long_token_wrapping_keeps_rgb_output_shape(self):
        image = torch.zeros((1, 24, 24, 3), dtype=torch.float32)
        font_name = next(iter(self.AddTextToImage.fonts.keys()))

        output, = self.node._execute_draw_on_batch_single(
            image=image,
            font_name=font_name,
            text_position="center_center",
            background_mode="full_width_strip",
            font_size=18,
            margin=1,
            line_spacing=1,
            text_color_hex="#ffffff",
            background_color_hex="#00000080",
            background_padding=1,
            auto_adapt=True,
            min_font_size=4,
            label_text="測試測試測試測試 Supercalifragilisticexpialidocious",
        )

        self.assertEqual(tuple(output.shape), (1, 24, 24, 3))
        self.assertEqual(output.dtype, torch.float32)
        self.assertTrue(torch.all(output >= 0.0))
        self.assertTrue(torch.all(output <= 1.0))

    def test_list_inputs_reuse_last_values_and_return_output_list(self):
        image_a = torch.zeros((1, 12, 12, 3), dtype=torch.float32)
        image_b = torch.ones((1, 12, 12, 3), dtype=torch.float32) * 0.1
        font_name = next(iter(self.AddTextToImage.fonts.keys()))

        outputs, = self.node.execute_draw_on_batch(
            image=[image_a, image_b],
            font_name=[font_name],
            text_position=["top_left"],
            background_mode=["text_box"],
            font_size=[8],
            margin=[1],
            line_spacing=[1],
            text_color_hex=["#ffffff"],
            background_color_hex=["#00000080"],
            background_padding=[1],
            auto_adapt=[True],
            min_font_size=[4],
            label_text=["one", "two"],
        )

        self.assertEqual(2, len(outputs))
        self.assertEqual(tuple(outputs[0].shape), (1, 12, 12, 3))
        self.assertEqual(tuple(outputs[1].shape), (1, 12, 12, 3))


    LOGGER = "ComfyUI_Text_Processor.add_text_to_image"
    EMPTY_WARNING = "[Add Text to Image] image input is empty; no image was output."
    PLACEHOLDER_WARNING = "Input image is None. Returning placeholder image."

    def draw(self, image, label_text, **mode):
        return self.node.execute_draw_on_batch(
            image=image,
            font_name=[next(iter(self.AddTextToImage.fonts.keys()))],
            text_position=["top_left"],
            background_mode=["text_box"],
            font_size=[8],
            margin=[1],
            line_spacing=[1],
            text_color_hex=["#ffffff"],
            background_color_hex=["#00000080"],
            background_padding=[1],
            auto_adapt=[True],
            min_font_size=[4],
            label_text=label_text,
            **mode,
        )[0]

    def draw_with_warnings(self, image, label_text, **mode):
        with self.assertLogs(self.LOGGER, level="WARNING") as logs:
            outputs = self.draw(image, label_text, **mode)
        return outputs, [record.getMessage() for record in logs.records]

    def test_empty_image_outputs_no_image_by_default(self):
        for image in ([None], None):
            for mode in ({"on_empty_image": ["skip"]}, {"on_empty_image": "skip"}, {"on_empty_image": ["other"]}, {}):
                with self.subTest(image=image, mode=mode):
                    outputs, warnings = self.draw_with_warnings(image, ["one"], **mode)
                    self.assertEqual([None], outputs)
                    self.assertEqual([self.EMPTY_WARNING], warnings)

    def test_placeholder_mode_keeps_the_black_image(self):
        for mode in (["placeholder"], "placeholder"):
            with self.subTest(mode=mode):
                outputs, warnings = self.draw_with_warnings([None, None], ["one"], on_empty_image=mode)
                self.assertEqual(2, len(outputs))
                for output in outputs:
                    self.assertTrue(torch.equal(torch.zeros((1, 64, 64, 3)), output))
                self.assertEqual([self.PLACEHOLDER_WARNING] * 2, warnings)

    def test_empty_entries_keep_their_position_and_labels(self):
        first = torch.zeros((1, 24, 24, 3))
        second = torch.full((1, 24, 24, 3), 0.1)
        labels = ["one", "two", "three"]
        outputs, warnings = self.draw_with_warnings([first, None, second], labels, on_empty_image=["skip"])

        self.assertEqual(3, len(outputs))
        self.assertIsNone(outputs[1])
        self.assertTrue(torch.equal(self.draw([first], ["one"])[0], outputs[0]))
        self.assertTrue(torch.equal(self.draw([second], ["three"])[0], outputs[2]))
        self.assertFalse(torch.equal(self.draw([second], ["two"])[0], outputs[2]))
        self.assertEqual([self.EMPTY_WARNING], warnings)

    def test_skip_warns_once_for_several_empty_entries(self):
        outputs, warnings = self.draw_with_warnings([None, None, None], ["one"], on_empty_image=["skip"])
        self.assertEqual([None, None, None], outputs)
        self.assertEqual([self.EMPTY_WARNING], warnings)

    def test_mode_list_does_not_lengthen_the_result(self):
        image = torch.zeros((1, 12, 12, 3))
        self.assertEqual(1, len(self.draw([image], ["one"], on_empty_image=["skip"] * 4)))

    def test_malformed_and_valid_images_do_not_depend_on_the_mode(self):
        valid = torch.zeros((1, 12, 12, 3))
        malformed = torch.ones((12, 12, 3))
        modes = ({"on_empty_image": ["skip"]}, {"on_empty_image": ["placeholder"]}, {})
        with self.assertLogs(self.LOGGER, level="ERROR") as logs:
            results = [self.draw([valid, malformed], ["one"], **mode) for mode in modes]
        self.assertEqual(
            ["Input image is not a valid batch tensor."] * 3, [record.getMessage() for record in logs.records]
        )
        for other in results[1:]:
            for expected, actual in zip(results[0], other, strict=True):
                self.assertTrue(torch.equal(expected, actual))

    def test_empty_option_is_appended_with_matching_defaults(self):
        input_types = self.AddTextToImage.INPUT_TYPES()
        self.assertEqual(["label_text", "on_empty_image"], list(input_types["optional"]))
        choices, options = input_types["optional"]["on_empty_image"]
        self.assertEqual(["skip", "placeholder"], list(choices))
        self.assertEqual("skip", options["default"])
        self.assertTrue(options["tooltip"].strip())
        signature = inspect.signature(self.AddTextToImage.execute_draw_on_batch)
        self.assertEqual(options["default"], signature.parameters["on_empty_image"].default)


if __name__ == "__main__":
    unittest.main()
