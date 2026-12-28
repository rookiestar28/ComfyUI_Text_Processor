"""The encoding direction of Base64 to Image: an image to base64 text, beside the unchanged decoding."""

import base64
import importlib
import inspect
import io
import json
import logging
import struct
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "tests" / "fixtures" / "base64_image_contract_v1.json"
OFF = ("", "", "", "off")
SIGNATURES = {"PNG": b"\x89PNG\r\n\x1a\n", "JPEG": b"\xff\xd8\xff", "WEBP": b"RIFF"}
MIME_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def _contract():
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _values(height=4, width=5, channels=3, offset=0):
    """uint8 pixels with every channel different from its neighbours."""
    count = height * width * channels
    return ((np.arange(count) * 11 + offset) % 256).astype(np.uint8).reshape(height, width, channels)


def _tensor(values, batch=True):
    tensor = torch.from_numpy(values.astype(np.float32) / 255.0)
    return tensor.unsqueeze(0) if batch else tensor


def _chunks(data):
    """The chunk types of a PNG, in file order."""
    kinds, position = [], 8
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kinds.append(data[position + 4:position + 8].decode("ascii"))
        position += 12 + length
    return kinds


class _EncodeCase(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("base64_image")
        self.node = self.module.Base64ToImage()

    def encode(self, image, **inputs):
        """The four encode outputs; a node used only to encode prints nothing when it works."""
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            result = self.node.base64_to_image("", encode_image=image, **inputs)
        self.assertEqual(10, len(result))
        self.assertEqual("ok", result[9])
        return result[6:]

    def picture(self, image, **inputs):
        """The encoded file, opened with Pillow."""
        text = self.encode(image, **inputs)[0]
        return Image.open(io.BytesIO(base64.b64decode(text, validate=True)))

    def warnings_of(self, image, **inputs):
        """Runs the encoder alone and returns (outputs, printed messages)."""
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image("", encode_image=image, **inputs)
        for record in captured.records:
            self.assertIsNone(record.exc_info)
        return result, [record.getMessage() for record in captured.records]

    def assert_encode_failure(self, status, image, **inputs):
        result, messages = self.warnings_of(image, **inputs)
        self.assertEqual(("", "", "", status), result[6:])
        self.assertEqual([_contract()["encode_warnings"][status]], messages)
        self.assertEqual((None, None, 0, 0, False, "empty"), result[:6])


class EncodeSchemaTests(_EncodeCase):
    def test_the_four_new_inputs(self):
        optional = self.module.Base64ToImage.INPUT_TYPES()["optional"]
        expected = _contract()["node"]["optional_inputs"][2:]
        names = ["encode_image", "encode_mask", "encode_format", "encode_quality"]
        self.assertEqual(names, [item["name"] for item in expected])
        self.assertEqual(["base64_text", "on_failure", *names], list(optional))
        for item in expected:
            with self.subTest(input=item["name"]):
                kind, options = optional[item["name"]]
                self.assertEqual(item["type"], kind if isinstance(kind, str) else "COMBO")
                wanted = {key: value for key, value in item.items() if key not in ("name", "type", "options")}
                self.assertEqual(wanted, options)
                if "options" in item:
                    self.assertEqual(item["options"], kind)

    def test_keyword_defaults_match_the_widget_defaults(self):
        parameters = inspect.signature(self.module.Base64ToImage.base64_to_image).parameters
        self.assertEqual("PNG", parameters["encode_format"].default)
        self.assertEqual(95, parameters["encode_quality"].default)
        self.assertIsNone(parameters["encode_mask"].default)
        # Not None: a connected node that gave nothing hands over None.
        self.assertIsNotNone(parameters["encode_image"].default)


class EncodeFormatTests(_EncodeCase):
    def test_each_format_gives_its_type_and_signature(self):
        for name, signature in SIGNATURES.items():
            with self.subTest(format=name):
                text, data_uri, mime, _status = self.encode(_tensor(_values()), encode_format=name)
                data = base64.b64decode(text, validate=True)
                self.assertTrue(data.startswith(signature))
                self.assertEqual(MIME_TYPES[name], mime)
                self.assertEqual(f"data:{mime};base64,{text}", data_uri)
                self.assertNotIn("\n", text)
                self.assertEqual(0, len(text) % 4)

    def test_png_round_trip_is_exact_through_both_text_forms(self):
        height, width = 4, 5
        mask_values = _values(height, width, 1, offset=3)[:, :, 0]
        for channels in (1, 3, 4):
            for with_mask in (False, True):
                values = _values(height, width, channels)
                inputs = {"encode_mask": _tensor(mask_values)} if with_mask else {}
                text, data_uri, _mime, _status = self.encode(_tensor(values), **inputs)
                colors = np.repeat(values, 3, axis=2) if channels == 1 else values[:, :, :3]
                if with_mask:
                    transparency = 255 - mask_values
                    expected_mask = 1.0 - transparency.astype(np.float32) / 255.0
                elif channels == 4:
                    expected_mask = 1.0 - values[:, :, 3].astype(np.float32) / 255.0
                else:
                    expected_mask = np.zeros((height, width), dtype=np.float32)
                for form in (text, data_uri):
                    with self.subTest(channels=channels, mask=with_mask, prefixed=form is data_uri):
                        with self.assertNoLogs(self.module.logger, logging.WARNING):
                            decoded = self.node.base64_to_image(form)
                        self.assertEqual((width, height, True, "ok"), decoded[2:6])
                        self.assertTrue(torch.equal(_tensor(colors), decoded[0]))
                        np.testing.assert_allclose(expected_mask, decoded[1][0].numpy(), atol=1e-6)

    def test_modes_of_each_format(self):
        cases = (
            ("PNG", 1, False, "L"), ("PNG", 1, True, "LA"), ("PNG", 3, True, "RGBA"), ("PNG", 4, False, "RGBA"),
            ("JPEG", 1, False, "L"), ("JPEG", 3, False, "RGB"),
            ("WEBP", 1, False, "RGB"), ("WEBP", 3, False, "RGB"), ("WEBP", 1, True, "RGBA"),
        )
        for name, channels, with_mask, mode in cases:
            with self.subTest(format=name, channels=channels, mask=with_mask):
                inputs = {"encode_mask": torch.full((4, 5), 0.5)} if with_mask else {}
                picture = self.picture(_tensor(_values(channels=channels)), encode_format=name, **inputs)
                self.assertEqual((mode, (5, 4)), (picture.mode, picture.size))

    def test_lossy_formats_stay_close(self):
        values = np.tile(np.linspace(0, 255, 32).astype(np.uint8)[None, :, None], (24, 1, 3))
        for name in ("JPEG", "WEBP"):
            with self.subTest(format=name):
                picture = self.picture(_tensor(values), encode_format=name)
                decoded = np.asarray(picture.convert("RGB"), dtype=np.int16)
                self.assertLess(float(np.abs(decoded - values.astype(np.int16)).mean()), 4.0)

    def test_quality_changes_jpeg_and_webp_only(self):
        image = _tensor(_values(32, 32))
        for name in ("JPEG", "WEBP"):
            with self.subTest(format=name):
                low = self.encode(image, encode_format=name, encode_quality=1)[0]
                high = self.encode(image, encode_format=name, encode_quality=100)[0]
                self.assertLess(len(low), len(high))
        self.assertEqual(self.encode(image, encode_quality=1), self.encode(image, encode_quality=100))

    def test_the_same_input_gives_the_same_bytes_and_no_metadata(self):
        image = _tensor(_values(16, 16))
        for name in SIGNATURES:
            with self.subTest(format=name):
                first = self.encode(image, encode_format=name)
                self.assertEqual(first, self.encode(image, encode_format=name))
                picture = Image.open(io.BytesIO(base64.b64decode(first[0])))
                for key in ("exif", "icc_profile", "comment", "parameters", "prompt", "workflow"):
                    self.assertFalse(picture.info.get(key), key)
        data = base64.b64decode(self.encode(image)[0])
        self.assertEqual({"IHDR", "IDAT", "IEND"}, set(_chunks(data)))


class EncodeValueTests(_EncodeCase):
    def test_values_are_clipped_and_rounded(self):
        inputs = [1.2, -0.1, float("nan"), float("inf"), float("-inf"), 127.6 / 255.0]
        expected = [255, 0, 0, 255, 0, 128]
        image = torch.tensor(inputs, dtype=torch.float32).reshape(1, 1, len(inputs), 1)
        self.assertEqual(expected, list(np.asarray(self.picture(image))[0]))

    def test_the_mask_is_cleaned_and_then_inverted(self):
        inputs = [1.0, 0.0, float("nan"), float("inf"), -3.0, 0.25]
        expected_alpha = [0, 255, 255, 0, 255, 191]
        image = torch.zeros(1, 1, len(inputs), 3)
        mask = torch.tensor(inputs, dtype=torch.float32).reshape(1, 1, len(inputs))
        alpha = self.picture(image, encode_mask=mask).getchannel("A")
        self.assertEqual(expected_alpha, list(np.asarray(alpha)[0]))

    def test_a_bool_mask_and_a_single_mask_are_accepted(self):
        image = torch.zeros(1, 2, 2, 3)
        mask = torch.tensor([[True, False], [False, True]])
        for given in (mask, mask.unsqueeze(0)):
            alpha = self.picture(image, encode_mask=given).getchannel("A")
            self.assertEqual([[0, 255], [255, 0]], np.asarray(alpha).tolist())

    def test_every_floating_tensor_is_taken_as_it_is(self):
        values = _values(4, 5)
        plain = self.encode(_tensor(values))
        half = _tensor(values).to(torch.float16)
        double = _tensor(values).to(torch.float64)
        turned = _tensor(np.ascontiguousarray(values.transpose(1, 0, 2))).permute(0, 2, 1, 3)
        gradient = _tensor(values).requires_grad_(True)
        single = _tensor(values, batch=False)
        self.assertFalse(turned.is_contiguous())
        for label, image in (("half", half), ("double", double), ("turned", turned), ("gradient", gradient),
                             ("single", single)):
            with self.subTest(tensor=label):
                before = image.detach().clone()
                self.assertEqual(plain, self.encode(image))
                self.assertTrue(torch.equal(before, image.detach()))

    def test_the_input_tensors_stay_unchanged(self):
        image = torch.tensor([1.5, float("nan"), -1.0]).reshape(1, 1, 3, 1)
        mask = torch.tensor([[2.0, float("nan"), -1.0]])
        before = (image.clone(), mask.clone())
        self.encode(image, encode_mask=mask)
        for given, copy in zip((image, mask), before):
            self.assertTrue(torch.equal(given.nan_to_num(7.0), copy.nan_to_num(7.0)))


class EncodeFailureTests(_EncodeCase):
    def test_options_outside_the_lists(self):
        image = _tensor(_values())
        for name in ("png", "GIF", "", None, 5, ["PNG"]):
            with self.subTest(format=name):
                self.assert_encode_failure("invalid_option", image, encode_format=name)
        for quality in (0, 101, -1, True, 95.0, "95", None):
            with self.subTest(quality=quality):
                self.assert_encode_failure("invalid_option", image, encode_quality=quality)

    def test_no_image(self):
        for image in (None, torch.zeros(0, 4, 4, 3)):
            self.assert_encode_failure("empty", image)

    def test_unusable_images(self):
        cases = {
            "text": "image", "array": np.zeros((1, 2, 2, 3), dtype=np.float32), "list": [[0.0]],
            "uint8": torch.zeros(1, 2, 2, 3, dtype=torch.uint8), "int": torch.zeros(1, 2, 2, 3, dtype=torch.int64),
            "bool": torch.zeros(1, 2, 2, 3, dtype=torch.bool), "rank2": torch.zeros(2, 2),
            "rank5": torch.zeros(1, 1, 2, 2, 3), "no_height": torch.zeros(1, 0, 2, 3),
            "no_width": torch.zeros(1, 2, 0, 3), "two_channels": torch.zeros(1, 2, 2, 2),
            "no_channel": torch.zeros(1, 2, 2, 0),
        }
        for label, image in cases.items():
            with self.subTest(image=label):
                self.assert_encode_failure("invalid_image", image)

    def test_unusable_masks(self):
        image = torch.zeros(1, 2, 3, 3)
        cases = {
            "other_size": torch.zeros(1, 3, 2), "rank1": torch.zeros(6), "rank4": torch.zeros(1, 1, 2, 3),
            "int": torch.zeros(1, 2, 3, dtype=torch.int64), "uint8": torch.zeros(2, 3, dtype=torch.uint8),
            "no_entry": torch.zeros(0, 2, 3), "text": "mask",
        }
        for label, mask in cases.items():
            with self.subTest(mask=label):
                self.assert_encode_failure("invalid_mask", image, encode_mask=mask)

    def test_a_mask_without_an_image_has_no_effect(self):
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            self.assertEqual(OFF, self.node.base64_to_image(self.valid_text(), encode_mask="mask")[6:])

    def valid_text(self):
        buffer = io.BytesIO()
        Image.new("RGB", (3, 2), (1, 2, 3)).save(buffer, "PNG")
        return base64.b64encode(buffer.getvalue()).decode("ascii")

    def test_pixel_side_and_byte_limits(self):
        image = torch.zeros(1, 4, 5, 3)
        with mock.patch.object(self.module, "MAX_PIXELS", 20):
            self.encode(image)
        with mock.patch.object(self.module, "MAX_PIXELS", 19):
            self.assert_encode_failure("too_large", image)
        for name in ("JPEG", "WEBP"):
            with self.subTest(format=name):
                with mock.patch.dict(self.module.SIDE_LIMITS, {name: 5}):
                    self.encode(image, encode_format=name)
                    self.assert_encode_failure("too_large", torch.zeros(1, 4, 6, 3), encode_format=name)
                    self.assert_encode_failure("too_large", torch.zeros(1, 6, 4, 3), encode_format=name)
                    self.encode(torch.zeros(1, 4, 6, 3))  # PNG has no side limit of its own
        size = len(base64.b64decode(self.encode(image)[0]))
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", size):
            self.encode(image)
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", size - 1):
            self.assert_encode_failure("too_large", image)

    def test_the_real_side_limits_refuse_before_any_conversion(self):
        for name, side in (("JPEG", 65501), ("WEBP", 16384)):
            with self.subTest(format=name):
                image = torch.zeros(1, 1, side, 1)
                with mock.patch.object(self.module, "_unit_values", side_effect=AssertionError("converted")):
                    self.assert_encode_failure("too_large", image, encode_format=name)

    def test_the_largest_sides_of_the_formats_are_written(self):
        for name, side in (("JPEG", 65500), ("WEBP", 16383)):
            with self.subTest(format=name):
                picture = self.picture(torch.zeros(1, 1, side, 1), encode_format=name)
                self.assertEqual((side, 1), picture.size)

    def test_unexpected_errors_never_leave_the_node(self):
        image = _tensor(_values())
        for error in (RuntimeError("CANARY-33"), MemoryError(), OSError("CANARY-33")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(self.module.Image, "fromarray", side_effect=error):
                    result, messages = self.warnings_of(image)
                self.assertEqual(("", "", "", "error"), result[6:])
                self.assertEqual([_contract()["encode_warnings"]["error"]], messages)

    def test_interrupts_pass_through(self):
        class Interrupted(BaseException):
            pass

        for error in (KeyboardInterrupt(), SystemExit(), Interrupted()):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(self.module.Image, "fromarray", side_effect=error):
                    with self.assertRaises(type(error)):
                        self.node.base64_to_image("", encode_image=_tensor(_values()))

    def test_odd_values_never_raise(self):
        odd = (None, 0, 1.5, True, "x", b"x", [], {}, object(), float("nan"))
        with mock.patch.object(self.module.logger, "warning"):
            for value in odd:
                for name in ("base64_text", "on_failure", "encode_image", "encode_mask", "encode_format",
                             "encode_quality"):
                    with self.subTest(name=name, value=repr(value)[:20]):
                        inputs = {"encode_image": _tensor(_values()), name: value}
                        self.assertEqual(10, len(self.node.base64_to_image(**inputs)))

    def test_encode_warnings_are_static(self):
        contract = _contract()
        self.assertEqual(contract["encode_warnings"], {**self.module._ENCODE_WARNINGS})
        self.assertEqual(contract["encode_notices"], {**self.module._ENCODE_NOTICES})
        statuses = ["off", "ok", "empty", "invalid_image", "invalid_mask", "invalid_option", "too_large", "error"]
        self.assertEqual(statuses, contract["encode_statuses"])
        self.assertEqual(statuses[2:], list(contract["encode_warnings"]))
        for status in statuses:
            self.assertIn(status, self.node.OUTPUT_TOOLTIPS[9])
        for text in (*self.module._ENCODE_WARNINGS.values(), *self.module._ENCODE_NOTICES.values()):
            self.assertTrue(text.startswith("[Base64 to Image] "))


class EncodeNoticeTests(_EncodeCase):
    def test_only_the_first_image_of_a_batch_is_encoded(self):
        first, second = _values(), _values(offset=100)
        batch = torch.cat((_tensor(first), _tensor(second)))
        result, messages = self.warnings_of(batch)
        self.assertEqual("ok", result[9])
        self.assertEqual([_contract()["encode_notices"]["batch"]], messages)
        self.assertEqual(self.encode(_tensor(first))[0], result[6])

    def test_jpeg_says_when_transparency_was_dropped(self):
        image = torch.zeros(1, 2, 2, 3)
        result, messages = self.warnings_of(image, encode_format="JPEG", encode_mask=torch.full((2, 2), 0.5))
        self.assertEqual("ok", result[9])
        self.assertEqual([_contract()["encode_notices"]["transparency"]], messages)
        opaque = torch.ones(1, 2, 2, 4)
        self.encode(opaque, encode_format="JPEG")  # no notice: nothing was transparent
        self.encode(image, encode_format="JPEG", encode_mask=torch.zeros(2, 2))
        self.assertEqual("RGB", self.picture(opaque, encode_format="JPEG").mode)

    def test_a_failed_encoding_gives_no_notice(self):
        batch = torch.zeros(2, 2, 2, 3)
        self.assert_encode_failure("invalid_mask", batch, encode_mask=torch.zeros(3, 3))

    def test_the_size_is_never_changed(self):
        picture = self.picture(torch.zeros(1, 3, 1500, 3), encode_format="JPEG")
        self.assertEqual((1500, 3), picture.size)


class EncodeDirectionTests(_EncodeCase):
    def valid_text(self, width=3):
        buffer = io.BytesIO()
        Image.new("RGB", (width, 2), (1, 2, 3)).save(buffer, "PNG")
        return base64.b64encode(buffer.getvalue()).decode("ascii")

    def test_without_an_image_the_node_only_decodes(self):
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            result = self.node.base64_to_image(self.valid_text())
        self.assertEqual((3, 2, True, "ok"), result[2:6])
        self.assertEqual(OFF, result[6:])
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image("")
        self.assertEqual(1, len(captured.records))
        self.assertEqual(OFF, result[6:])

    def test_both_directions_in_one_run(self):
        image = _tensor(_values())
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            result = self.node.base64_to_image(self.valid_text(), encode_image=image)
        self.assertEqual((3, 2, True, "ok"), result[2:6])
        self.assertEqual(self.encode(image), result[6:])

    def test_a_failure_of_one_direction_leaves_the_other_whole(self):
        image = _tensor(_values())
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image("not base64!", encode_image=image)
        self.assertEqual("invalid_base64", result[5])
        self.assertEqual(self.encode(image), result[6:])
        self.assertEqual(1, len(captured.records))
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image(self.valid_text(), encode_image="not an image")
        self.assertEqual((3, 2, True, "ok"), result[2:6])
        self.assertEqual("invalid_image", result[9])
        self.assertEqual(1, len(captured.records))

    def test_the_empty_text_is_silent_only_while_encoding(self):
        image = _tensor(_values())
        for text in ("", " \t\r\n", None):
            with self.subTest(text=text):
                with self.assertNoLogs(self.module.logger, logging.WARNING):
                    result = self.node.base64_to_image(text, encode_image=image)
                self.assertEqual((None, None, 0, 0, False, "empty"), result[:6])
        for text in ("data:image/png;base64,", 7):
            with self.subTest(text=text):
                with self.assertLogs(self.module.logger, logging.WARNING) as captured:
                    result = self.node.base64_to_image(text, encode_image=image)
                self.assertEqual("empty", result[5])
                self.assertEqual([_contract()["warnings"]["empty"]], [r.getMessage() for r in captured.records])

    def test_a_connected_node_that_gave_nothing(self):
        # Connected means that the argument arrived: the decode text stays silent, the encoder says why.
        result, messages = self.warnings_of(None)
        self.assertEqual("empty", result[9])
        self.assertEqual([_contract()["encode_warnings"]["empty"]], messages)

    def test_the_placeholder_is_unchanged_while_encoding(self):
        result = self.node.base64_to_image("", on_failure="placeholder", encode_image=_tensor(_values()))
        self.assertEqual((64, 64, False, "empty"), result[2:6])
        self.assertEqual((1, 64, 64, 3), tuple(result[0].shape))

    def test_the_shared_failure_result_keeps_its_six_values(self):
        # Advanced Image Loader appends its own output to it.
        for placeholder in (False, True):
            self.assertEqual(6, len(self.module._failure_result("empty", placeholder)))


if __name__ == "__main__":
    unittest.main()
