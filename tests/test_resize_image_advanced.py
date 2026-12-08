import inspect
import unittest

import torch

from resize_image_advanced import ResizeImageAdvanced


def _solid_image(height, width, color):
    tensor = torch.zeros((1, height, width, 3), dtype=torch.float32)
    tensor[:, :, :, 0] = float(color[0])
    tensor[:, :, :, 1] = float(color[1])
    tensor[:, :, :, 2] = float(color[2])
    return tensor


def _split_image(height=2, width=4):
    image = torch.zeros((1, height, width, 3), dtype=torch.float32)
    image[:, :, : width // 2, 0] = 0.25
    image[:, :, width // 2 :, 0] = 0.75
    return image


class ResizeImageAdvancedTests(unittest.TestCase):
    def setUp(self):
        self.node = ResizeImageAdvanced()

    def resize(self, image, **overrides):
        kwargs = {
            "resize_mode": "explicit",
            "width": 4,
            "height": 4,
            "aspect_ratio": "original",
            "proportional_width": 1,
            "proportional_height": 1,
            "fit": "fill",
            "method": "nearest",
            "scale_to_side": "None",
            "scale_to_length": 4,
            "background_color": "#000000",
            "crop_position": "center",
            "round_to_multiple": "None",
            "device": "cpu",
        }
        kwargs.update(overrides)
        return self.node.resize(image=image, **kwargs)

    def test_input_types_expose_kj_and_layerstyle_controls(self):
        required = self.node.INPUT_TYPES()["required"]

        self.assertIn("resize_mode", required)
        self.assertIn("width", required)
        self.assertIn("height", required)
        self.assertIn("aspect_ratio", required)
        self.assertIn("scale_to_side", required)
        self.assertIn("scale_to_length", required)
        self.assertIn("background_color", required)
        self.assertIn("mask", self.node.INPUT_TYPES()["optional"])
        self.assertIn("letterbox", required["fit"][0])
        self.assertIn("crop", required["fit"][0])
        self.assertIn("fill", required["fit"][0])
        self.assertIn("resize", required["fit"][0])
        self.assertIn("pad", required["fit"][0])
        self.assertIn("pad_edge", required["fit"][0])
        self.assertIn("pad_edge_pixel", required["fit"][0])
        self.assertIn("pillarbox_blur", required["fit"][0])
        self.assertIn("total_pixels", required["fit"][0])
        self.assertIn("nearest-exact", required["method"][0])
        self.assertIn("nvidia_rtx_vsr", required["method"][0])
        self.assertIn("device", required)

    def test_explicit_resize_derives_zero_dimension_and_returns_empty_mask(self):
        image = _solid_image(2, 4, (0.5, 0.25, 0.0))

        output, width, height, mask = self.resize(image, width=8, height=0, fit="fill")

        self.assertEqual((width, height), (8, 4))
        self.assertEqual(tuple(output.shape), (1, 4, 8, 3))
        self.assertEqual(tuple(mask.shape), (1, 4, 8))
        self.assertTrue(torch.all(mask == 0.0))

    def test_resize_fit_preserves_aspect_without_padding(self):
        image = _solid_image(2, 4, (1.0, 0.0, 0.0))

        output, width, height, _mask = self.resize(image, width=4, height=4, fit="resize")

        self.assertEqual((width, height), (4, 2))
        self.assertEqual(tuple(output.shape), (1, 2, 4, 3))

    def test_aspect_ratio_mode_scales_to_presets_and_total_pixels(self):
        image = _solid_image(4, 6, (0.0, 0.0, 1.0))

        output, width, height, _mask = self.resize(
            image,
            resize_mode="aspect_ratio",
            aspect_ratio="16:9",
            scale_to_side="longest",
            scale_to_length=16,
            fit="fill",
        )

        self.assertEqual((width, height), (16, 9))
        self.assertEqual(tuple(output.shape), (1, 9, 16, 3))

        output, width, height, _mask = self.resize(
            image,
            resize_mode="aspect_ratio",
            aspect_ratio="1:1",
            scale_to_side="total_pixel(kilo pixel)",
            scale_to_length=1,
            fit="fill",
        )

        self.assertEqual((width, height), (31, 31))
        self.assertEqual(tuple(output.shape), (1, 31, 31, 3))

    def test_custom_aspect_ratio_and_round_to_multiple(self):
        image = _solid_image(3, 5, (0.2, 0.4, 0.6))

        output, width, height, _mask = self.resize(
            image,
            resize_mode="aspect_ratio",
            aspect_ratio="custom",
            proportional_width=3,
            proportional_height=2,
            scale_to_side="height",
            scale_to_length=7,
            round_to_multiple="4",
            fit="fill",
        )

        self.assertEqual((width, height), (12, 8))
        self.assertEqual(tuple(output.shape), (1, 8, 12, 3))

    def test_letterbox_uses_background_color_and_aligns_mask(self):
        image = _solid_image(2, 4, (1.0, 0.0, 0.0))
        mask = torch.ones((1, 2, 4), dtype=torch.float32)

        output, width, height, out_mask = self.resize(
            image,
            width=4,
            height=4,
            fit="letterbox",
            background_color="#00ff00",
            mask=mask,
        )

        self.assertEqual((width, height), (4, 4))
        self.assertEqual(tuple(output.shape), (1, 4, 4, 3))
        self.assertTrue(torch.allclose(output[:, 0, :, :], torch.tensor([0.0, 1.0, 0.0]).view(1, 1, 3)))
        self.assertTrue(torch.allclose(output[:, 1:3, :, :], torch.tensor([1.0, 0.0, 0.0]).view(1, 1, 1, 3)))
        self.assertTrue(torch.all(out_mask[:, 0, :] == 0.0))
        self.assertTrue(torch.all(out_mask[:, 1:3, :] == 1.0))
        self.assertTrue(torch.all(out_mask[:, 3, :] == 0.0))

    def test_crop_position_keeps_selected_edge_and_mask_alignment(self):
        image = _split_image()
        mask = torch.zeros((1, 2, 4), dtype=torch.float32)
        mask[:, :, 2:] = 1.0

        output, width, height, out_mask = self.resize(
            image,
            width=2,
            height=2,
            fit="crop",
            crop_position="right",
            mask=mask,
        )

        self.assertEqual((width, height), (2, 2))
        self.assertGreater(float(output[..., 0].mean()), 0.7)
        self.assertTrue(torch.all(out_mask == 1.0))

    def test_kj_pad_edge_pixel_and_total_pixels_modes_are_preserved(self):
        image = torch.zeros((1, 2, 4, 3), dtype=torch.float32)
        image[0, :, :, 0] = torch.tensor([[0.0, 0.33, 0.66, 1.0], [0.0, 0.33, 0.66, 1.0]])

        output, width, height, _mask = self.resize(
            image,
            width=4,
            height=4,
            fit="pad_edge_pixel",
            background_color="#00ff00",
        )

        self.assertEqual((width, height), (4, 4))
        self.assertTrue(torch.allclose(output[0, 0, :, 0], torch.tensor([0.0, 0.33, 0.66, 1.0]), atol=0.02))
        self.assertTrue(torch.all(output[0, 0, :, 1] == 0.0))

        output, width, height, _mask = self.resize(
            image,
            width=10,
            height=10,
            fit="total_pixels",
        )

        self.assertEqual((width, height), (14, 7))
        self.assertEqual(tuple(output.shape), (1, 7, 14, 3))

    def test_invalid_inputs_fail_clearly(self):
        image = _solid_image(2, 4, (0.0, 0.0, 0.0))

        with self.assertRaisesRegex(ValueError, "Invalid background_color"):
            self.resize(image, fit="letterbox", background_color="not-a-color")

        with self.assertRaisesRegex(ValueError, "custom aspect ratio"):
            self.resize(
                image,
                resize_mode="aspect_ratio",
                aspect_ratio="custom",
                proportional_width=0,
                proportional_height=1,
            )

        with self.assertRaisesRegex(ValueError, "expected IMAGE tensor"):
            self.resize(torch.zeros((2, 4, 3), dtype=torch.float32))

        with self.assertRaisesRegex(ValueError, "target dimensions"):
            self.resize(image, width=999999, height=999999)

    def test_nvidia_rtx_vsr_option_is_exposed_and_dependency_gated(self):
        image = _solid_image(2, 2, (0.0, 0.0, 1.0))

        with self.assertRaisesRegex((ImportError, RuntimeError), "NVIDIA RTX Video Super Resolution"):
            self.resize(image, width=4, height=4, method="nvidia_rtx_vsr", device="cpu")


EMPTY_IMAGE_WARNING = "[Resize Image Advanced] image input is empty; resize skipped and no image was output."
LOGGER_NAME = ResizeImageAdvanced.__module__
SKIPPED_RESULT = (None, 0, 0, None)
REQUIRED_INPUTS = [
    "image",
    "resize_mode",
    "width",
    "height",
    "aspect_ratio",
    "proportional_width",
    "proportional_height",
    "fit",
    "method",
    "scale_to_side",
    "scale_to_length",
    "background_color",
    "crop_position",
    "round_to_multiple",
    "device",
]
# Saved UI workflows restore widget values by position, so this prefix must never change.
LEGACY_WIDGET_ORDER = REQUIRED_INPUTS[1:]


class ResizeImageAdvancedEmptyImageTests(unittest.TestCase):
    def setUp(self):
        self.node = ResizeImageAdvanced()

    def resize(self, image, **overrides):
        kwargs = {
            "resize_mode": "explicit",
            "width": 4,
            "height": 4,
            "aspect_ratio": "original",
            "proportional_width": 1,
            "proportional_height": 1,
            "fit": "fill",
            "method": "nearest",
            "scale_to_side": "None",
            "scale_to_length": 4,
            "background_color": "#000000",
            "crop_position": "center",
            "round_to_multiple": "None",
            "device": "cpu",
        }
        kwargs.update(overrides)
        return self.node.resize(image=image, **kwargs)

    def assert_one_empty_image_warning(self, logs):
        self.assertEqual([EMPTY_IMAGE_WARNING], [record.getMessage() for record in logs.records])
        self.assertEqual(["WARNING"], [record.levelname for record in logs.records])

    def test_empty_image_skip_returns_no_outputs_and_warns(self):
        for mask in (None, torch.ones((1, 4, 4), dtype=torch.float32)):
            with self.subTest(mask_supplied=mask is not None):
                with self.assertLogs(LOGGER_NAME, level="WARNING") as logs:
                    result = self.resize(None, mask=mask, on_empty_image="skip")
                self.assertEqual(SKIPPED_RESULT, result)
                self.assert_one_empty_image_warning(logs)

    def test_empty_image_skip_ignores_other_invalid_inputs(self):
        with self.assertLogs(LOGGER_NAME, level="WARNING") as logs:
            result = self.resize(
                None,
                on_empty_image="skip",
                fit="letterbox",
                background_color="not-a-color",
                width=999999,
                height=999999,
                method="nvidia_rtx_vsr",
                device="gpu",
                mask="not-a-mask",
            )
        self.assertEqual(SKIPPED_RESULT, result)
        self.assert_one_empty_image_warning(logs)

    def test_empty_image_error_mode_keeps_current_error(self):
        for mode in ("error", "Skip", "unknown", None, 1):
            with self.subTest(mode=mode):
                with self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                    with self.assertRaisesRegex(ValueError, r"^expected IMAGE tensor with shape B,H,W,C$"):
                        self.resize(None, on_empty_image=mode)

    def test_default_mode_matches_widget_default(self):
        widget_default = self.node.INPUT_TYPES()["optional"]["on_empty_image"][1]["default"]
        signature_default = inspect.signature(ResizeImageAdvanced.resize).parameters["on_empty_image"].default
        self.assertEqual("skip", widget_default)
        self.assertEqual(widget_default, signature_default)

        with self.assertLogs(LOGGER_NAME, level="WARNING") as logs:
            result = self.resize(None)
        self.assertEqual(SKIPPED_RESULT, result)
        self.assert_one_empty_image_warning(logs)

    def test_skip_never_applies_to_malformed_tensors(self):
        cases = {
            "rank 3": (torch.zeros((2, 4, 3)), "expected IMAGE tensor with shape"),
            "not a tensor": ([[0.0]], "expected IMAGE tensor with shape"),
            "batch 0": (torch.zeros((0, 2, 2, 3)), "non-empty batch"),
            "height 0": (torch.zeros((1, 0, 2, 3)), "non-empty batch"),
            "two channels": (torch.zeros((1, 2, 2, 2)), "unsupported IMAGE channel count"),
        }
        for mode in ("skip", "error"):
            for name, (image, message) in cases.items():
                with self.subTest(mode=mode, case=name):
                    with self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                        with self.assertRaisesRegex(ValueError, message):
                            self.resize(image, on_empty_image=mode)

    def test_non_empty_outputs_identical_in_both_modes(self):
        image = _split_image(2, 4)
        mask = torch.zeros((1, 2, 4), dtype=torch.float32)
        mask[:, :, :2] = 1.0
        for fit in ("fill", "letterbox", "crop", "pad_edge_pixel"):
            for source_mask in (None, mask):
                with self.subTest(fit=fit, mask_supplied=source_mask is not None):
                    with self.assertNoLogs(LOGGER_NAME, level="WARNING"):
                        results = [
                            self.resize(image, fit=fit, width=6, height=6, mask=source_mask, **mode)
                            for mode in ({"on_empty_image": "skip"}, {"on_empty_image": "error"}, {})
                        ]
                    first = results[0]
                    for other in results[1:]:
                        self.assertTrue(torch.equal(first[0], other[0]))
                        self.assertEqual(first[1:3], other[1:3])
                        self.assertTrue(torch.equal(first[3], other[3]))

    def test_on_empty_image_schema_and_widget_order(self):
        input_types = self.node.INPUT_TYPES()
        self.assertEqual(REQUIRED_INPUTS, list(input_types["required"]))
        self.assertEqual(["mask", "on_empty_image"], list(input_types["optional"]))

        choices, options = input_types["optional"]["on_empty_image"]
        self.assertEqual(["skip", "error"], list(choices))
        self.assertTrue(options.get("tooltip", "").strip())

        widgets = [
            name
            for group in ("required", "optional")
            for name, spec in input_types[group].items()
            if not (isinstance(spec[0], str) and spec[0] in ("IMAGE", "MASK"))
        ]
        self.assertEqual(LEGACY_WIDGET_ORDER + ["on_empty_image"], widgets)

        self.assertEqual(("IMAGE", "INT", "INT", "MASK"), ResizeImageAdvanced.RETURN_TYPES)
        self.assertEqual(("image", "width", "height", "mask"), ResizeImageAdvanced.RETURN_NAMES)
        self.assertEqual("resize", ResizeImageAdvanced.FUNCTION)
        self.assertEqual(4, len(ResizeImageAdvanced.OUTPUT_TOOLTIPS))


if __name__ == "__main__":
    unittest.main()
