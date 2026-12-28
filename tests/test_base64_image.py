import base64
import importlib
import importlib.util
import io
import json
import logging
import re
import struct
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image, ImageFile, PngImagePlugin


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "tests" / "fixtures" / "base64_image_contract_v1.json"
FORBIDDEN_PUBLIC_TEXT = re.compile(
    r"(?i)(?:[A-Z]:\\|/home/|\.planning|reference/|https?://|api[_-]?key|cookie|secret|token)"
)
CANARY = "CANARY-7f3a91"
NOT_ENCODED = ("", "", "", "off")  # the four appended outputs while no image is connected
FAILURE_STATUSES = ("empty", "invalid_base64", "too_large", "invalid_image", "pixel_limit", "error")


def _contract():
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _module():
    return importlib.import_module("base64_image")


def _encode(raw):
    return base64.b64encode(raw).decode("ascii")


def _image_bytes(image, fmt, **save_kwargs):
    buffer = io.BytesIO()
    image.save(buffer, fmt, **save_kwargs)
    return buffer.getvalue()


def _png_needing_padding(image):
    """PNG bytes whose base64 form needs padding with any Pillow/zlib build.

    The encoded PNG length depends on the encoder build: a length divisible by 3 has no
    base64 padding, which silently voids the padding vectors. Each extra tEXt character
    adds exactly one byte, so one of three lengths is never a multiple of 3.
    """
    for extra in range(3):
        info = PngImagePlugin.PngInfo()
        info.add_text("pad", "x" * extra)
        raw = _image_bytes(image, "PNG", pnginfo=info)
        if len(raw) % 3:
            return raw
    raise AssertionError("no PNG length needing base64 padding")


def _png_header_only(width, height):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


class _NodeCase(unittest.TestCase):
    def setUp(self):
        self.module = _module()
        self.node = self.module.Base64ToImage()

    def run_node(self, *args, **kwargs):
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            return self.node.base64_to_image(*args, **kwargs)

    def decode_ok(self, text, **kwargs):
        result = self.run_node(text, **kwargs)
        image, mask, width, height, loaded, status = result[:6]
        self.assertEqual(NOT_ENCODED, result[6:])
        self.assertEqual("ok", status)
        self.assertIs(True, loaded)
        self.assertIsInstance(image, torch.Tensor)
        self.assertEqual(torch.float32, image.dtype)
        self.assertEqual(torch.float32, mask.dtype)
        self.assertEqual("cpu", image.device.type)
        self.assertEqual(4, image.dim())
        self.assertEqual((1, height, width, 3), tuple(image.shape))
        self.assertEqual((1, height, width), tuple(mask.shape))
        self.assertGreaterEqual(float(image.min()), 0.0)
        self.assertLessEqual(float(image.max()), 1.0)
        self.assertGreaterEqual(float(mask.min()), 0.0)
        self.assertLessEqual(float(mask.max()), 1.0)
        return result

    def assert_failure(self, status, *args, **kwargs):
        """Run one input in both on_failure modes; each must warn once and never raise."""
        warnings = _contract()["warnings"]
        results = {}
        for mode in ("skip", "placeholder"):
            with self.subTest(mode=mode, status=status):
                with self.assertLogs(self.module.logger, logging.WARNING) as captured:
                    result = self.node.base64_to_image(*args, on_failure=mode, **kwargs)
                self.assertEqual([warnings[status]], [record.getMessage() for record in captured.records])
                self.assertEqual(10, len(result))
                self.assertEqual(NOT_ENCODED, result[6:])
                image, mask, width, height, loaded, got_status = result[:6]
                self.assertEqual(status, got_status)
                self.assertIs(False, loaded)
                if mode == "skip":
                    self.assertIsNone(image)
                    self.assertIsNone(mask)
                    self.assertEqual((0, 0), (width, height))
                else:
                    self.assertEqual((1, 64, 64, 3), tuple(image.shape))
                    self.assertEqual((1, 64, 64), tuple(mask.shape))
                    self.assertEqual(torch.float32, image.dtype)
                    self.assertEqual(torch.float32, mask.dtype)
                    self.assertEqual(0.0, float(image.abs().max()))
                    self.assertEqual(0.0, float(mask.abs().max()))
                    self.assertEqual((64, 64), (width, height))
                results[mode] = result
        return results


class Base64ImageContractTests(_NodeCase):
    def test_fixture_is_complete_and_public_safe(self):
        text = CONTRACT_PATH.read_text(encoding="utf-8")
        contract = json.loads(text)
        self.assertEqual(1, contract["schema_version"])
        self.assertEqual("clean_room_behavioral_reimplementation", contract["provenance"])
        rules = contract["hardening_rules"]
        self.assertEqual(11, len(rules))
        test_names = {name for case in (Base64ImageContractTests, Base64ImageDecodeTests, Base64ImageFailureTests)
                      for name in dir(case) if name.startswith("test_")}
        for rule, test_name in rules.items():
            self.assertIn(test_name, test_names, rule)
        self.assertEqual(list(FAILURE_STATUSES), list(contract["warnings"]))
        self.assertIsNone(FORBIDDEN_PUBLIC_TEXT.search(text))

    def test_decode_schema_exact(self):
        expected = _contract()["node"]
        node_class = self.module.Base64ToImage
        input_types = node_class.INPUT_TYPES()
        self.assertEqual({"optional"}, set(input_types))
        optional = input_types["optional"]
        self.assertEqual([item["name"] for item in expected["optional_inputs"]], list(optional))

        text_type, text_options = optional["base64_text"]
        self.assertEqual("STRING", text_type)
        self.assertEqual(
            {"default": "", "multiline": True, "tooltip": expected["optional_inputs"][0]["tooltip"]},
            text_options,
        )
        mode_type, mode_options = optional["on_failure"]
        self.assertEqual(["skip", "placeholder"], list(mode_type))
        self.assertEqual({"default": "skip", "tooltip": expected["optional_inputs"][1]["tooltip"]}, mode_options)

        self.assertEqual(tuple(item["type"] for item in expected["outputs"]), node_class.RETURN_TYPES)
        self.assertEqual(tuple(item["name"] for item in expected["outputs"]), node_class.RETURN_NAMES)
        self.assertEqual(tuple(item["tooltip"] for item in expected["outputs"]), node_class.OUTPUT_TOOLTIPS)
        self.assertEqual(expected["function"], node_class.FUNCTION)
        self.assertEqual(expected["category"], node_class.CATEGORY)
        self.assertEqual(expected["description"], node_class.DESCRIPTION)
        self.assertEqual(expected["search_aliases"], node_class.SEARCH_ALIASES)
        self.assertFalse(getattr(node_class, "OUTPUT_NODE", False))
        # No pass-through strings and no resize options.
        for name in ("job_id", "user_id", "category", "width", "height", "resize", "keep_aspect"):
            self.assertNotIn(name, optional)

        self.assertEqual({expected["node_id"]: node_class}, self.module.NODE_CLASS_MAPPINGS)
        self.assertEqual({expected["node_id"]: expected["display_name"]}, self.module.NODE_DISPLAY_NAME_MAPPINGS)

    def test_frozen_constants(self):
        constants = _contract()["constants"]
        for name, value in constants.items():
            actual = getattr(self.module, name)
            self.assertEqual(value, list(actual) if isinstance(actual, tuple) else actual, name)
        self.assertNotIn("MPO", self.module.OPEN_FORMATS)
        self.assertEqual(self.module.OPEN_FORMATS + ("MPO",), self.module.ALLOWED_FORMATS)

    def test_node_defines_no_cache_or_validation_hooks(self):
        node_class = self.module.Base64ToImage
        self.assertFalse(hasattr(node_class, "IS_CHANGED"))
        self.assertFalse(hasattr(node_class, "VALIDATE_INPUTS"))
        self.assertFalse(hasattr(node_class, "fingerprint_inputs"))

    def test_module_passes_registry_validator_rule(self):
        spec = importlib.util.spec_from_file_location(
            "_publish_candidate_validator", ROOT / "scripts" / "validate_publish_candidate.py"
        )
        validator = importlib.util.module_from_spec(spec)
        # Dataclasses in the validator resolve their module through sys.modules.
        sys.modules[spec.name] = validator
        try:
            spec.loader.exec_module(validator)
        finally:
            sys.modules.pop(spec.name, None)
        source = (ROOT / "base64_image.py").read_bytes()
        validator.validate_registry_scan_surface("base64_image.py", source)
        text = source.decode("utf-8")
        for forbidden in ("compile(", "exec(", "eval(", "import socket", "urllib", "requests", "http"):
            self.assertNotIn(forbidden, text)
        for forbidden in ("reference/", ".planning"):
            self.assertNotIn(forbidden, text)

    def test_raw_ids_absent_and_synthetic_coexistence(self):
        mappings = self.module.NODE_CLASS_MAPPINGS
        # Every ID is namespaced, so no external pack's raw ID can be registered or overwritten.
        self.assertTrue(all(node_id.startswith("TP_") for node_id in mappings))
        for raw_id in ("Base64ToImage", "Base64ImageLoader"):
            self.assertNotIn(raw_id, mappings)
        external = {"Base64ToImage": object, "Base64ImageLoader": object}
        combined = dict(external)
        combined.update(mappings)
        self.assertIs(self.module.Base64ToImage, combined["TP_Base64ToImage"])
        self.assertIs(object, combined["Base64ToImage"])


class Base64ImageDecodeTests(_NodeCase):
    def png(self, image):
        return _encode(_image_bytes(image, "PNG"))

    def test_plain_png_and_text_forms(self):
        image = Image.new("RGB", (3, 2), (10, 20, 30))
        image.putpixel((2, 1), (255, 0, 128))
        text = _encode(_png_needing_padding(image))
        reference = self.decode_ok(text)
        out_image, out_mask, width, height = reference[:4]
        self.assertEqual((3, 2), (width, height))
        self.assertEqual(0.0, float(out_mask.abs().max()))
        self.assertTrue(torch.allclose(out_image[0, 1, 2], torch.tensor([1.0, 0.0, 128 / 255])))
        self.assertTrue(torch.allclose(out_image[0, 0, 0], torch.tensor([10 / 255, 20 / 255, 30 / 255])))

        unpadded = text.rstrip("=")
        self.assertNotEqual(unpadded, text, "fixture must need padding")
        wrapped = "\r\n".join(text[i:i + 76] for i in range(0, len(text), 76))
        variants = {
            "data_uri": "data:image/png;base64," + text,
            "prefix_case": "DATA:IMAGE/PNG;BASE64," + text,
            "mime_wrapping": " \t" + wrapped + "\n\f\v",
            "missing_padding": unpadded,
            "subtype_chars": "data:image/x-icon.v2+png;base64," + text,
        }
        for name, variant in variants.items():
            with self.subTest(name=name):
                result = self.decode_ok(variant)
                self.assertTrue(torch.equal(reference[0], result[0]))
                self.assertTrue(torch.equal(reference[1], result[1]))
                self.assertEqual(reference[2:], result[2:])

    def test_repeated_calls_are_deterministic(self):
        text = self.png(Image.new("RGBA", (4, 3), (1, 2, 3, 77)))
        first = self.decode_ok(text)
        second = self.decode_ok(text)
        self.assertTrue(torch.equal(first[0], second[0]))
        self.assertTrue(torch.equal(first[1], second[1]))

    def test_decode_alpha_masks(self):
        rgba = Image.new("RGBA", (3, 1))
        rgba.putpixel((0, 0), (200, 100, 50, 0))
        rgba.putpixel((1, 0), (200, 100, 50, 128))
        rgba.putpixel((2, 0), (200, 100, 50, 255))
        image, mask, *_ = self.decode_ok(self.png(rgba))
        self.assertTrue(torch.allclose(mask[0, 0], torch.tensor([1.0, 1 - 128 / 255, 0.0])))
        self.assertTrue(torch.allclose(image[0, 0, 1], torch.tensor([200 / 255, 100 / 255, 50 / 255])))

        palette = Image.new("P", (2, 1))
        palette.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
        palette.putpixel((0, 0), 0)
        palette.putpixel((1, 0), 1)
        image, mask, *_ = self.decode_ok(_encode(_image_bytes(palette, "PNG", transparency=0)))
        self.assertEqual([1.0, 0.0], mask[0, 0].tolist())
        self.assertTrue(torch.allclose(image[0, 0, 1], torch.tensor([0.0, 1.0, 0.0])))

        gray_alpha = Image.new("LA", (2, 1))
        gray_alpha.putpixel((0, 0), (100, 0))
        gray_alpha.putpixel((1, 0), (100, 255))
        image, mask, *_ = self.decode_ok(self.png(gray_alpha))
        self.assertEqual([1.0, 0.0], mask[0, 0].tolist())
        self.assertTrue(torch.allclose(image[0, 0, 1], torch.full((3,), 100 / 255)))

    def test_decode_exif_orientation(self):
        image = Image.new("RGB", (3, 2), (255, 255, 255))
        exif = Image.Exif()
        exif[0x0112] = 6
        result = self.decode_ok(_encode(_image_bytes(image, "JPEG", exif=exif.tobytes(), quality=95)))
        self.assertEqual((2, 3), (result[2], result[3]))
        self.assertEqual((1, 3, 2, 3), tuple(result[0].shape))

    def test_animated_gif_first_frame(self):
        red = Image.new("RGB", (2, 2), (255, 0, 0))
        blue = Image.new("RGB", (2, 2), (0, 0, 255))
        raw = _image_bytes(red, "GIF", save_all=True, append_images=[blue])
        with Image.open(io.BytesIO(raw)) as check:
            self.assertGreater(check.n_frames, 1)
        image, *_ = self.decode_ok(_encode(raw))
        self.assertEqual(1, image.shape[0])
        self.assertTrue(torch.allclose(image[0, 0, 0], torch.tensor([1.0, 0.0, 0.0])))

    def test_mpo_primary_image_accepted(self):
        red = Image.new("RGB", (4, 4), (255, 0, 0))
        blue = Image.new("RGB", (4, 4), (0, 0, 255))
        raw = _image_bytes(red, "MPO", save_all=True, append_images=[blue])
        with Image.open(io.BytesIO(raw)) as check:
            self.assertEqual("MPO", check.format)
        image, *_ = self.decode_ok(_encode(raw))
        self.assertEqual(1, image.shape[0])
        self.assertGreater(float(image[0, 0, 0, 0]), 0.9)
        self.assertLess(float(image[0, 0, 0, 2]), 0.1)

    def test_cmyk_and_other_formats(self):
        cmyk = Image.new("CMYK", (2, 2), (0, 255, 255, 0))
        image, *_ = self.decode_ok(_encode(_image_bytes(cmyk, "JPEG", quality=95)))
        self.assertGreater(float(image[0, 0, 0, 0]), 0.9)
        self.assertLess(float(image[0, 0, 0, 1]), 0.1)
        base = Image.new("RGB", (3, 2), (0, 128, 255))
        for fmt in ("WEBP", "BMP", "TIFF", "GIF"):
            with self.subTest(fmt=fmt):
                kwargs = {"lossless": True} if fmt == "WEBP" else {}
                result = self.decode_ok(_encode(_image_bytes(base, fmt, **kwargs)))
                self.assertEqual((3, 2), (result[2], result[3]))

    def test_sixteen_bit_images_are_normalized_without_clipping(self):
        gray = Image.new("I;16", (2, 1))
        gray.putpixel((0, 0), 30000)
        gray.putpixel((1, 0), 65535)
        cases = {"png": _image_bytes(gray, "PNG"), "tiff": _image_bytes(gray, "TIFF")}
        big_endian = Image.frombytes("I;16B", (2, 1), struct.pack(">HH", 30000, 65535))
        cases["tiff_big_endian"] = _image_bytes(big_endian, "TIFF")
        for name, raw in cases.items():
            with self.subTest(name=name):
                with Image.open(io.BytesIO(raw)) as check:
                    self.assertTrue(check.mode.startswith("I;16"), check.mode)
                image, mask, *_ = self.decode_ok(_encode(raw))
                self.assertTrue(torch.allclose(image[0, 0, 0], torch.full((3,), 30000 / 65535)))
                self.assertTrue(torch.allclose(image[0, 0, 1], torch.ones(3)))
                self.assertEqual(0.0, float(mask.abs().max()))

    def test_sixteen_bit_transparency_mask(self):
        gray = Image.new("I;16", (3, 1))
        for x, value in enumerate((30000, 1000, 30000)):
            gray.putpixel((x, 0), value)
        raw = _image_bytes(gray, "PNG", transparency=30000)
        with Image.open(io.BytesIO(raw)) as check:
            self.assertEqual(30000, check.info.get("transparency"))
        _, mask, *_ = self.decode_ok(_encode(raw))
        self.assertEqual([1.0, 0.0, 1.0], mask[0, 0].tolist())

    def test_thirty_two_bit_and_float_refused(self):
        for mode in ("I", "F"):
            with self.subTest(mode=mode):
                raw = _image_bytes(Image.new(mode, (2, 2), 5), "TIFF")
                self.assert_failure("invalid_image", _encode(raw))

    def test_success_ignores_mode(self):
        text = self.png(Image.new("RGBA", (2, 2), (9, 8, 7, 100)))
        skip = self.decode_ok(text, on_failure="skip")
        placeholder = self.decode_ok(text, on_failure="placeholder")
        self.assertTrue(torch.equal(skip[0], placeholder[0]))
        self.assertTrue(torch.equal(skip[1], placeholder[1]))
        self.assertEqual(skip[2:], placeholder[2:])


class Base64ImageFailureTests(_NodeCase):
    def setUp(self):
        super().setUp()
        self.valid = _encode(_png_needing_padding(Image.new("RGB", (3, 2), (1, 2, 3))))

    def test_padding_fixture_is_independent_of_the_png_encoder(self):
        # Plain PNG lengths vary by encoder build; include images whose plain length is a
        # multiple of 3 (no padding), the case a Linux CI build produced for the 3 x 2 PNG.
        residues = set()
        for width in range(1, 25):
            image = Image.new("RGB", (width, 2), (width, 2, 3))
            residues.add(len(_image_bytes(image, "PNG")) % 3)
            raw = _png_needing_padding(image)
            self.assertNotEqual(0, len(raw) % 3, width)
            with Image.open(io.BytesIO(raw)) as reopened:
                self.assertEqual(image.tobytes(), reopened.convert("RGB").tobytes())
        self.assertIn(0, residues, "the sweep must include a plain PNG that needs no padding")

    def test_empty_variants(self):
        for value in ("", "   \r\n\t", "data:image/png;base64,", "data:image/png;base64,  \n", None, 7, b"QUJD"):
            with self.subTest(value=value):
                self.assert_failure("empty", value)

    def test_argument_absent_defaults_to_skip(self):
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image()
        self.assertEqual((None, None, 0, 0, False, "empty", *NOT_ENCODED), result)
        self.assertEqual(1, len(captured.records))
        with self.assertLogs(self.module.logger, logging.WARNING):
            self.assertEqual((None, None, 0, 0, False, "empty", *NOT_ENCODED), self.node.base64_to_image(base64_text=""))

    def test_on_failure_unknown_values_select_skip(self):
        for mode in ("other", "PLACEHOLDER", None, 1, True, np.array(["placeholder"])):
            with self.subTest(mode=repr(mode)):
                with self.assertLogs(self.module.logger, logging.WARNING):
                    result = self.node.base64_to_image("", on_failure=mode)
                self.assertEqual((None, None, 0, 0, False, "empty", *NOT_ENCODED), result)

    def test_decode_rejects_inserted_garbage(self):
        middle = len(self.valid) // 2
        for name, text in {
            "bad_character": self.valid[:middle] + "!!" + self.valid[middle:],
            # Four characters keep the length valid, so only strict decoding can refuse them.
            "bad_quantum": self.valid[:middle] + "!@#$" + self.valid[middle:],
            "unicode_space": self.valid[:middle] + " " + self.valid[middle:],
            "url_safe": self.valid.replace("+", "-").replace("/", "_") + "-_",
            "inner_padding": self.valid[:8] + "=" + self.valid[8:],
        }.items():
            with self.subTest(name=name):
                self.assert_failure("invalid_base64", text)

    def test_padding_rules(self):
        core = self.valid.rstrip("=")
        needed = (4 - len(core) % 4) % 4
        self.assertIn(needed, (1, 2), "fixture must need padding")
        for name, text in {
            "bad_length": "QUJDR",
            "excess_padding": core + "===",
            "pad_after_full_quantum": "QUJD=",
            "single_pad_needs_two": "QQ=",
            "double_pad_needs_one": "QUI==",
            "fixture_wrong_pad_count": core + "=" * (3 - needed),
        }.items():
            with self.subTest(name=name):
                self.assert_failure("invalid_base64", text)

    def test_padding_rule_does_not_depend_on_the_decoder(self):
        real_decode = base64.b64decode

        def padding_lenient_decode(payload, validate=False):
            core = payload.rstrip("=")
            return real_decode(core + "=" * (-len(core) % 4), validate=validate)

        core = self.valid.rstrip("=")
        needed = (4 - len(core) % 4) % 4
        with mock.patch.object(self.module.base64, "b64decode", side_effect=padding_lenient_decode):
            self.decode_ok(self.valid)
            for name, text in {
                "pad_after_full_quantum": "QUJD=",
                "single_pad_needs_two": "QQ=",
                "double_pad_needs_one": "QUI==",
                "fixture_wrong_pad_count": core + "=" * (3 - needed),
            }.items():
                with self.subTest(name=name):
                    self.assert_failure("invalid_base64", text)

    def test_decode_prefix_grammar(self):
        for name, text in {
            "non_image_data_uri": "data:text/plain;base64," + self.valid,
            "missing_base64_marker": "data:image/png," + self.valid,
            "missing_comma": "data:image/png;base64" + self.valid,
            "extra_parameter": "data:image/png;charset=utf-8;base64," + self.valid,
            "empty_subtype": "data:image/;base64," + self.valid,
            "bad_subtype_char": "data:image/p*g;base64," + self.valid,
            "marker_mid_string": "xxxbase64," + self.valid,
            "prefix_not_at_start": "x data:image/png;base64," + self.valid,
        }.items():
            with self.subTest(name=name):
                self.assert_failure("invalid_base64", text)

    def test_decode_refuses_exotic_formats(self):
        ppm = b"P6\n2 2\n255\n" + bytes(12)
        eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 2 2\n%%EndComments\nshowpage\n"
        with Image.open(io.BytesIO(ppm)) as check:
            self.assertEqual("PPM", check.format)
        for name, raw in {"ppm": ppm, "eps": eps, "random_bytes": bytes(range(64)) * 3}.items():
            with self.subTest(name=name):
                self.assert_failure("invalid_image", _encode(raw))

        truncated = _image_bytes(Image.new("RGB", (64, 64), (5, 6, 7)), "PNG")
        self.assert_failure("invalid_image", _encode(truncated[: len(truncated) // 2]))

    def test_open_is_restricted_to_the_allow_list(self):
        real_open = Image.open
        with mock.patch.object(self.module.Image, "open", side_effect=real_open) as spy:
            self.decode_ok(self.valid)
        self.assertEqual(1, spy.call_count)
        self.assertEqual(self.module.OPEN_FORMATS, spy.call_args.kwargs.get("formats"))

    def test_post_open_format_assertion_is_independent(self):
        real_open = Image.open
        ppm = b"P6\n2 2\n255\n" + bytes(12)

        def open_without_allow_list(fp, mode="r", formats=None):
            return real_open(fp, mode)

        with mock.patch.object(self.module.Image, "open", side_effect=open_without_allow_list):
            self.assert_failure("invalid_image", _encode(ppm))

    def test_decode_bounds(self):
        with mock.patch.object(self.module, "MAX_INPUT_CHARS", 16):
            self.assert_failure("too_large", "A" * 17)
            self.assert_failure("empty", " " * 16)
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", 4):
            # Exactly the cap passes the byte bound (and is then not an image), padded or not.
            self.assert_failure("invalid_image", "AAAAAA==")
            self.assert_failure("invalid_image", "AAAAAA")
            self.assert_failure("too_large", "AAAAAAA=")
            self.assert_failure("too_large", "AAAAAAA")
        with mock.patch.object(self.module, "MAX_PIXELS", 16):
            self.decode_ok(_encode(_image_bytes(Image.new("RGB", (4, 4)), "PNG")))
            self.assert_failure("pixel_limit", _encode(_image_bytes(Image.new("RGB", (5, 4)), "PNG")))

    def test_decode_header_bomb_with_global_disabled(self):
        bomb = _encode(_png_header_only(60000, 60000))
        original = Image.MAX_IMAGE_PIXELS
        try:
            Image.MAX_IMAGE_PIXELS = None
            self.assert_failure("pixel_limit", bomb)
            self.assertIsNone(Image.MAX_IMAGE_PIXELS)
        finally:
            Image.MAX_IMAGE_PIXELS = original
        self.assert_failure("pixel_limit", bomb)
        self.assertEqual(original, Image.MAX_IMAGE_PIXELS)

    def test_pillow_globals_are_never_mutated(self):
        # Plant sentinels: a snapshot of inherited values cannot see a mutation that an
        # earlier test in the same process already made.
        original = (Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES)
        sentinel = (123_456_789, False)
        try:
            Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES = sentinel
            self.decode_ok(self.valid)
            with self.assertLogs(self.module.logger, logging.WARNING):
                self.node.base64_to_image(_encode(b"not an image"))
            self.assertEqual(sentinel, (Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES))
        finally:
            Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES = original

    def test_pillow_odd_exceptions_become_invalid_image(self):
        for error in (KeyError("x"), struct.error("x"), SyntaxError("x"), IndexError("x"), EOFError(), ValueError("x")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(self.module.Image, "open", side_effect=error):
                    self.assert_failure("invalid_image", self.valid)

    def test_decode_never_raises(self):
        with mock.patch.object(self.module.Image, "open", side_effect=MemoryError()):
            self.assert_failure("error", self.valid)
        for error in (RuntimeError("boom"), MemoryError()):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(self.module.torch, "from_numpy", side_effect=error):
                    self.assert_failure("error", self.valid)
        with mock.patch.object(self.module.base64, "b64decode", side_effect=RuntimeError("boom")):
            self.assert_failure("error", self.valid)

    def test_interrupts_are_not_swallowed(self):
        with mock.patch.object(self.module.Image, "open", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.node.base64_to_image(self.valid)

    def test_warnings_are_static_and_content_free(self):
        canary_text = f"{CANARY}!!{self.valid}"
        with self.assertLogs(self.module.logger, logging.WARNING) as captured:
            result = self.node.base64_to_image(canary_text, on_failure="placeholder")
        self.assertEqual("invalid_base64", result[5])
        logged = "\n".join(record.getMessage() for record in captured.records)
        self.assertNotIn(CANARY, logged)
        self.assertNotIn(CANARY, result[5])
        self.assertIn(logged, _contract()["warnings"].values())

        with mock.patch.object(self.module.Image, "open", side_effect=ValueError(CANARY)):
            with self.assertLogs(self.module.logger, logging.WARNING) as captured:
                result = self.node.base64_to_image(self.valid)
        self.assertNotIn(CANARY, "\n".join(record.getMessage() for record in captured.records))
        self.assertNotIn(CANARY, result[5])
        for record in captured.records:
            self.assertIsNone(record.exc_info)


if __name__ == "__main__":
    unittest.main()
