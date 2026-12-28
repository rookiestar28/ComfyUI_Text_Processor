import importlib
import inspect
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from image_folder_support import link_directory, make_folder_paths, use_modules


def _install_folder_paths_stub(tmp_path):
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    output_dir.mkdir()

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.base_path = str(tmp_path)
    folder_paths.get_output_directory = lambda: str(output_dir)
    folder_paths.get_input_directory = lambda: str(input_dir)
    folder_paths.get_filename_list = lambda _category: []
    folder_paths.get_annotated_filepath = lambda name: str(input_dir / name)
    folder_paths.annotated_filepath = lambda name: (name, None)
    folder_paths.get_temp_directory = lambda: str(tmp_path / "temp")

    def get_save_image_path(filename_prefix, _output_dir, _width, _height):
        return str(output_dir), filename_prefix, 1, "", filename_prefix

    folder_paths.get_save_image_path = get_save_image_path
    previous = sys.modules.get("folder_paths")
    sys.modules["folder_paths"] = folder_paths
    return previous, input_dir, output_dir


def _restore_folder_paths(previous):
    if previous is None:
        sys.modules.pop("folder_paths", None)
    else:
        sys.modules["folder_paths"] = previous


class MaskNodeBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.previous_folder_paths, self.input_dir, self.output_dir = _install_folder_paths_stub(self.tmp_path)
        sys.modules.pop("mask_nodes", None)
        self.mask_nodes = importlib.import_module("mask_nodes")

    def tearDown(self):
        sys.modules.pop("mask_nodes", None)
        _restore_folder_paths(self.previous_folder_paths)
        self.tmp.cleanup()

    def test_save_mask_preserves_files_preview_and_original_tensor_passthrough(self):
        mask = torch.tensor(
            [
                [[0.0, 0.5], [1.0, 0.25]],
                [[0.1, 0.2], [0.3, 0.4]],
            ],
            dtype=torch.float32,
        )
        expected_mask = mask.clone()
        node = self.mask_nodes.TP_SaveMask()

        result = node.save_mask(mask, filename_prefix="unit_mask")

        self.assertEqual(("MASK",), node.RETURN_TYPES)
        self.assertEqual(("mask",), node.RETURN_NAMES)
        self.assertEqual(("Saved mask tensor passthrough.",), node.OUTPUT_TOOLTIPS)
        self.assertTrue(node.OUTPUT_NODE)
        self.assertEqual({"ui", "result"}, set(result))
        self.assertEqual(1, len(result["result"]))
        self.assertIs(mask, result["result"][0])
        self.assertEqual(mask.shape, result["result"][0].shape)
        self.assertEqual(mask.dtype, result["result"][0].dtype)
        self.assertEqual(mask.device, result["result"][0].device)
        self.assertEqual(mask.requires_grad, result["result"][0].requires_grad)
        self.assertTrue(torch.equal(expected_mask, result["result"][0]))

        files = sorted(self.output_dir.glob("unit_mask_*.png"))
        self.assertEqual(2, len(files))
        with Image.open(files[0]) as saved:
            self.assertEqual(saved.mode, "L")
            self.assertEqual(saved.size, (2, 2))
            np.testing.assert_array_equal(
                np.array([[0, 127], [255, 63]], dtype=np.uint8),
                np.array(saved),
            )
        self.assertEqual(
            [
                {
                    "filename": "unit_mask_00001_.png",
                    "subfolder": "",
                    "type": "output",
                },
                {
                    "filename": "unit_mask_00002_.png",
                    "subfolder": "",
                    "type": "output",
                },
            ],
            result["ui"]["images"],
        )

    def assert_empty_mask_is_skipped(self, **kwargs):
        with self.assertLogs("mask_nodes", level="WARNING") as logs:
            result = self.mask_nodes.TP_SaveMask().save_mask(None, **kwargs)
        self.assertEqual({"ui": {"images": []}, "result": (None,)}, result)
        self.assertEqual(
            ["[Save Mask] mask input is empty; nothing was saved."],
            [record.getMessage() for record in logs.records],
        )
        self.assertEqual([], list(self.output_dir.iterdir()))

    def test_save_mask_skips_an_empty_mask_by_default(self):
        self.assert_empty_mask_is_skipped()

    def test_save_mask_skip_does_not_resolve_a_save_path(self):
        def refuse(*_args):
            raise AssertionError("an empty mask must not reach the save path")

        sys.modules["folder_paths"].get_save_image_path = refuse
        self.assert_empty_mask_is_skipped(on_empty_mask="skip")

    def test_save_mask_error_mode_keeps_the_current_error(self):
        for mode in ("error", "Skip", "unknown", None, 1):
            with self.subTest(mode=mode), self.assertNoLogs("mask_nodes", level="WARNING"):
                with self.assertRaisesRegex(AttributeError, "'NoneType' object has no attribute 'dim'"):
                    self.mask_nodes.TP_SaveMask().save_mask(None, on_empty_mask=mode)

    def test_save_mask_skip_never_applies_to_malformed_masks(self):
        for mode in ("skip", "error"):
            with self.subTest(mode=mode), self.assertNoLogs("mask_nodes", level="WARNING"):
                with self.assertRaises(AttributeError):
                    self.mask_nodes.TP_SaveMask().save_mask([[0.0]], on_empty_mask=mode)
                with self.assertRaises(IndexError):
                    self.mask_nodes.TP_SaveMask().save_mask(torch.zeros(3), on_empty_mask=mode)

    def test_save_mask_saves_masks_the_same_way_in_every_mode(self):
        for mask in (torch.ones((2, 3)), torch.ones((2, 2, 3))):
            for mode in ({"on_empty_mask": "skip"}, {"on_empty_mask": "error"}, {}):
                with self.subTest(rank=mask.dim(), mode=mode):
                    with self.assertNoLogs("mask_nodes", level="WARNING"):
                        result = self.mask_nodes.TP_SaveMask().save_mask(mask, "both_modes", **mode)
                    self.assertIs(mask, result["result"][0])
                    self.assertEqual(1 if mask.dim() == 2 else 2, len(result["ui"]["images"]))

    def test_save_mask_empty_option_is_appended_with_matching_defaults(self):
        node_class = self.mask_nodes.TP_SaveMask
        input_types = node_class.INPUT_TYPES()
        self.assertEqual(["mask", "filename_prefix"], list(input_types["required"]))
        self.assertEqual(["on_empty_mask"], list(input_types["optional"]))
        choices, options = input_types["optional"]["on_empty_mask"]
        self.assertEqual(["skip", "error"], list(choices))
        self.assertEqual("skip", options["default"])
        self.assertTrue(options["tooltip"].strip())
        self.assertEqual(
            options["default"], inspect.signature(node_class.save_mask).parameters["on_empty_mask"].default
        )

    def test_load_mask_returns_single_batch_float_mask_in_zero_to_one_range(self):
        image = Image.fromarray(np.array([[0, 128], [255, 64]], dtype=np.uint8), mode="L")
        image.save(self.input_dir / "mask.png")
        node = self.mask_nodes.TP_LoadMask()

        mask, = node.load_mask("mask.png")

        self.assertEqual(tuple(mask.shape), (1, 2, 2))
        self.assertEqual(mask.dtype, torch.float32)
        self.assertGreaterEqual(float(mask.min()), 0.0)
        self.assertLessEqual(float(mask.max()), 1.0)
        self.assertAlmostEqual(float(mask[0, 1, 0]), 1.0)

    def test_load_mask_input_types_prefers_comfyui_content_type_filter(self):
        folder_paths = sys.modules["folder_paths"]
        calls = []
        folder_paths.get_filename_list = lambda _category: ["mask.png", "notes.txt", "photo.webp"]

        def filter_files_content_types(files, content_types):
            calls.append((list(files), list(content_types)))
            return [file for file in files if file.endswith((".png", ".webp"))]

        folder_paths.filter_files_content_types = filter_files_content_types

        input_types = self.mask_nodes.TP_LoadMask.INPUT_TYPES()

        self.assertEqual([(["mask.png", "notes.txt", "photo.webp"], ["image"])], calls)
        self.assertEqual(["mask.png", "photo.webp"], input_types["required"]["image"][0])

    def test_load_mask_input_types_filters_extensions_when_content_type_helper_is_missing(self):
        folder_paths = sys.modules["folder_paths"]
        folder_paths.get_filename_list = lambda _category: ["mask.png", "notes.txt", "photo.webp"]

        input_types = self.mask_nodes.TP_LoadMask.INPUT_TYPES()

        self.assertEqual(["mask.png", "photo.webp"], input_types["required"]["image"][0])

    def test_load_mask_input_types_keeps_recursive_extension_fallback(self):
        folder_paths = sys.modules["folder_paths"]
        folder_paths.get_filename_list = lambda _category: (_ for _ in ()).throw(AttributeError("missing"))
        nested = self.input_dir / "nested"
        nested.mkdir()
        Image.new("RGB", (1, 1), (1, 2, 3)).save(nested / "mask.png")
        (nested / "notes.txt").write_text("not an image", encoding="utf-8")

        input_types = self.mask_nodes.TP_LoadMask.INPUT_TYPES()

        self.assertEqual(["nested/mask.png"], input_types["required"]["image"][0])

    def test_load_mask_does_not_ask_the_host_path_helpers(self):
        # The oldest supported Core does not keep these inside its folders, so the node has its own check.
        def refuse(*_args):
            raise AssertionError("the host helper must not be asked")

        folder_paths = sys.modules["folder_paths"]
        folder_paths.exists_annotated_filepath = refuse
        folder_paths.get_annotated_filepath = refuse
        Image.new("L", (1, 1), 1).save(self.input_dir / "mask.png")

        self.assertTrue(self.mask_nodes.TP_LoadMask.VALIDATE_INPUTS("mask.png"))
        self.mask_nodes.TP_LoadMask().load_mask("mask.png")
        invalid = self.mask_nodes.TP_LoadMask.VALIDATE_INPUTS("missing.png")
        self.assertIsInstance(invalid, str)
        self.assertIn("Invalid mask image file", invalid)


class LoadMaskBoundaryTests(unittest.TestCase):
    """Load Mask reads only inside the allowed folders, whatever the host's own helpers accept."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stub, self.folders = make_folder_paths(self.root)
        self.registered = self.root / "registered"
        self.registered.mkdir()
        for path in (self.root / "x.png", self.registered / "mask.png", self.folders["input"] / "mask.png"):
            Image.new("L", (2, 2), 128).save(path)
        module, = use_modules(self, self.stub, "mask_nodes", registered=[self.registered])
        self.node_class = module.TP_LoadMask

    def refuse_like_core(self):
        """Core 0.47.0 keeps its two helpers inside the folder; 0.22.3 does not."""
        joined = self.stub.get_annotated_filepath
        exists = self.stub.exists_annotated_filepath

        def inside(name):
            path = os.path.abspath(joined(name))
            root = str(self.folders["input"])
            return os.path.commonpath((root, path)) == root

        def get_annotated_filepath(name):
            if not inside(name):
                raise ValueError("Invalid file path")
            return joined(name)

        self.stub.get_annotated_filepath = get_annotated_filepath
        self.stub.exists_annotated_filepath = lambda name: inside(name) and exists(name)

    def assert_loads(self, name):
        self.assertTrue(self.node_class.VALIDATE_INPUTS(name))
        self.assertEqual((1, 2, 2), tuple(self.node_class().load_mask(name)[0].shape))

    def assert_refused(self, name):
        self.assertEqual(f"Invalid mask image file: {name}", self.node_class.VALIDATE_INPUTS(name))
        with self.assertRaises(ValueError) as caught:
            self.node_class().load_mask(name)
        self.assertEqual(f"Invalid mask image file: {name}", str(caught.exception))

    def test_a_parent_name_is_refused(self):
        self.assert_refused("../x.png")

    def test_an_absolute_file_outside_is_refused(self):
        self.assert_refused(str(self.root / "x.png"))

    def test_a_link_out_of_the_folder_is_refused(self):
        external = self.root / "external"
        external.mkdir()
        Image.new("L", (2, 2), 1).save(external / "mask.png")
        link_directory(external, self.folders["input"] / "link")

        self.assert_refused("link/mask.png")

    def test_input_names_and_a_registered_file_are_read_on_both_host_tiers(self):
        for tier in ("0.22.3", "0.47.0"):
            if tier == "0.47.0":
                self.refuse_like_core()
            with self.subTest(tier=tier):
                self.assert_loads("mask.png")
                self.assert_loads("mask.png [input]")
                self.assert_loads(str(self.registered / "mask.png"))
                self.assert_refused("../x.png")
                self.assert_refused(str(self.root / "x.png"))
                self.assert_refused("missing.png")

    def test_a_broken_file_gives_the_same_text(self):
        (self.folders["input"] / "broken.png").write_text("not an image", encoding="utf-8")

        with self.assertRaises(ValueError) as caught:
            self.node_class().load_mask("broken.png")
        self.assertEqual("Invalid mask image file: broken.png", str(caught.exception))


class ImageCropperBehaviorTests(unittest.TestCase):
    def setUp(self):
        import image_cropper

        self.image_cropper = image_cropper
        self.node = image_cropper.NODE_CLASS_MAPPINGS["ImageCropper"]()

    def crop(self, image, **overrides):
        kwargs = {
            "enable_fixed_crop": False,
            "fixed_crop_side": "shortest",
            "fixed_crop_length": 4,
            "aspect_ratio": "1:1",
            "proportional_width": 1,
            "proportional_height": 1,
            "alignment": "center",
            "offset_x": 0,
            "offset_y": 0,
            "scale_to_side": "longest",
            "scale_to_length": 6,
            "interpolation_mode": "nearest",
        }
        kwargs.update(overrides)
        return self.node.execute(image=image, **kwargs)

    def assert_empty_image_is_skipped(self, **kwargs):
        with self.assertLogs("image_cropper", level="WARNING") as logs:
            result = self.crop(None, **kwargs)
        self.assertEqual((None,), result)
        self.assertEqual(
            ["[Image Cropper] image input is empty; crop skipped and no image was output."],
            [record.getMessage() for record in logs.records],
        )

    def test_empty_image_is_skipped_by_default(self):
        self.assert_empty_image_is_skipped()

    def test_empty_image_skip_ignores_other_invalid_inputs(self):
        self.assert_empty_image_is_skipped(
            on_empty_image="skip",
            interpolation_mode="not a mode",
            aspect_ratio="not a ratio",
            mask="not a mask",
        )

    def test_empty_image_error_mode_keeps_the_current_error(self):
        for mode in ("error", "Skip", "unknown", None, 1):
            with self.subTest(mode=mode), self.assertNoLogs("image_cropper", level="WARNING"):
                with self.assertRaisesRegex(TypeError, "object of type 'NoneType' has no len"):
                    self.crop(None, on_empty_image=mode)

    def test_skip_never_applies_to_malformed_images(self):
        empty_batch = torch.zeros((0, 2, 2, 3))
        for mode in ("skip", "error"):
            with self.subTest(mode=mode), self.assertNoLogs("image_cropper", level="WARNING"):
                with self.assertRaisesRegex(TypeError, "object of type 'int' has no len"):
                    self.crop(1, on_empty_image=mode)
                self.assertIs(empty_batch, self.crop(empty_batch, on_empty_image=mode)[0])

    def test_images_are_cropped_the_same_way_in_every_mode(self):
        image = torch.rand((2, 4, 6, 3), dtype=torch.float32)
        with self.assertNoLogs("image_cropper", level="WARNING"):
            skip, = self.crop(image, on_empty_image="skip")
            error, = self.crop(image, on_empty_image="error")
            omitted, = self.crop(image)
        self.assertEqual((2, 6, 6, 3), tuple(skip.shape))
        self.assertTrue(torch.equal(skip, error))
        self.assertTrue(torch.equal(skip, omitted))

    def test_empty_option_is_appended_with_matching_defaults(self):
        node_class = type(self.node)
        input_types = node_class.INPUT_TYPES()
        self.assertEqual(["mask", "on_empty_image"], list(input_types["optional"]))
        self.assertNotIn("on_empty_image", input_types["required"])
        choices, options = input_types["optional"]["on_empty_image"]
        self.assertEqual(["skip", "error"], list(choices))
        self.assertEqual("skip", options["default"])
        self.assertTrue(options["tooltip"].strip())
        self.assertEqual(
            options["default"], inspect.signature(node_class.execute).parameters["on_empty_image"].default
        )

    def test_center_square_crop_preserves_selected_content(self):
        image = torch.zeros((1, 4, 6, 3), dtype=torch.float32)
        image[:, :, :1, 0] = 1.0
        image[:, :, 5:, 1] = 1.0

        output, = self.node.execute(
            image=image,
            enable_fixed_crop=False,
            fixed_crop_side="shortest",
            fixed_crop_length=4,
            aspect_ratio="1:1",
            proportional_width=1,
            proportional_height=1,
            alignment="center",
            offset_x=0,
            offset_y=0,
            scale_to_side="None",
            scale_to_length=4,
            interpolation_mode="nearest",
        )

        self.assertEqual(tuple(output.shape), (1, 4, 4, 3))
        self.assertTrue(torch.all(output[..., 0] == 0.0))
        self.assertTrue(torch.all(output[..., 1] == 0.0))

    def test_crop_then_scale_to_width_updates_dimensions(self):
        image = torch.zeros((1, 4, 6, 3), dtype=torch.float32)

        output, = self.node.execute(
            image=image,
            enable_fixed_crop=False,
            fixed_crop_side="shortest",
            fixed_crop_length=4,
            aspect_ratio="1:1",
            proportional_width=1,
            proportional_height=1,
            alignment="center",
            offset_x=0,
            offset_y=0,
            scale_to_side="width",
            scale_to_length=8,
            interpolation_mode="nearest",
        )

        self.assertEqual(tuple(output.shape), (1, 8, 8, 3))

    def test_mask_center_can_shift_center_crop(self):
        image = torch.zeros((1, 16, 24, 3), dtype=torch.float32)
        image[:, :, 0:12, 0] = 0.25
        image[:, :, 12:24, 0] = 0.75
        mask = torch.zeros((1, 16, 24), dtype=torch.float32)
        mask[:, :, 19:24] = 1.0

        unmasked, = self.node.execute(
            image=image,
            enable_fixed_crop=False,
            fixed_crop_side="shortest",
            fixed_crop_length=16,
            aspect_ratio="1:1",
            proportional_width=1,
            proportional_height=1,
            alignment="center",
            offset_x=0,
            offset_y=0,
            scale_to_side="None",
            scale_to_length=16,
            interpolation_mode="nearest",
        )
        masked, = self.node.execute(
            image=image,
            enable_fixed_crop=False,
            fixed_crop_side="shortest",
            fixed_crop_length=16,
            aspect_ratio="1:1",
            proportional_width=1,
            proportional_height=1,
            alignment="center",
            offset_x=0,
            offset_y=0,
            scale_to_side="None",
            scale_to_length=16,
            interpolation_mode="nearest",
            mask=mask,
        )

        self.assertEqual(tuple(masked.shape), (1, 16, 16, 3))
        self.assertGreater(float(masked[..., 0].mean()), float(unmasked[..., 0].mean()))


if __name__ == "__main__":
    unittest.main()
