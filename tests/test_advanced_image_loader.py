import base64
import importlib
import importlib.util
import inspect
import io
import json
import logging
import math
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "tests" / "fixtures" / "advanced_image_loader_contract_v1.json"
FORBIDDEN_PUBLIC_TEXT = re.compile(
    r"(?i)(?:[A-Z]:\\|/home/|\.planning|reference/|https?://|api[_-]?key|cookie|secret|token)"
)
CANARY = "CANARY-51d0c7"
MODES = ("skip", "placeholder")


def _contract():
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _image_bytes(image, fmt="PNG", **save_kwargs):
    buffer = io.BytesIO()
    image.save(buffer, fmt, **save_kwargs)
    return buffer.getvalue()


def _picture(width=3, height=2, offset=0):
    values = (np.arange(width * height * 3, dtype=np.uint16) * 7 + offset) % 256
    return Image.fromarray(values.astype(np.uint8).reshape(height, width, 3))


def _link_directory(target, link):
    """Creates a directory link; Windows falls back to a junction, which needs no privilege."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


class _LoaderCase(unittest.TestCase):
    """Runs the node against real input, output and temp folders below one temporary root."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folders = {name: self.root / name for name in ("input", "output", "temp")}
        for folder in self.folders.values():
            folder.mkdir()
        self.input_dir = self.folders["input"]

        stub = types.ModuleType("folder_paths")
        stub.get_input_directory = lambda: str(self.folders["input"])
        stub.get_output_directory = lambda: str(self.folders["output"])
        stub.get_temp_directory = lambda: str(self.folders["temp"])

        def annotated_filepath(name):
            # Same rule as ComfyUI: one separator character before the suffix is dropped with it.
            for folder in ("output", "input", "temp"):
                suffix = f"[{folder}]"
                if name.endswith(suffix):
                    return name[: -len(suffix) - 1], str(self.folders[folder])
            return name, None

        stub.annotated_filepath = annotated_filepath
        previous = sys.modules.get("folder_paths")
        sys.modules["folder_paths"] = stub
        sys.modules.pop("advanced_image_loader", None)
        self.addCleanup(self._restore, previous)
        self.module = importlib.import_module("advanced_image_loader")
        self.node_class = self.module.AdvancedImageLoader
        self.node = self.node_class()

    @staticmethod
    def _restore(previous):
        sys.modules.pop("advanced_image_loader", None)
        if previous is None:
            sys.modules.pop("folder_paths", None)
        else:
            sys.modules["folder_paths"] = previous

    def put(self, name, data, folder="input"):
        path = self.folders[folder] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def load_ok(self, **inputs):
        with self.assertNoLogs(self.module.logger, logging.WARNING):
            result = self.node.load_image(**inputs)
        self.assertEqual((True, "ok"), result[4:6])
        return result

    def assert_same_result(self, expected, actual):
        """Compares the six outputs that Base64 to Image also has."""
        self.assertEqual(expected[2:6], actual[2:6])
        for left, right in zip(expected[:2], actual[:2]):
            if left is None:
                self.assertIsNone(right)
            else:
                self.assertEqual(left.dtype, right.dtype)
                self.assertTrue(torch.equal(left, right))

    def assert_failure(self, status, **inputs):
        """Runs one input in both on_failure modes; each must warn once and never raise."""
        for mode in MODES:
            with self.assertLogs(self.module.logger, logging.WARNING) as captured:
                result = self.node.load_image(**inputs, on_failure=mode)
            self.assertEqual(
                [_contract()["warnings"][status]], [record.getMessage() for record in captured.records]
            )
            self.assertIsNone(captured.records[0].exc_info)
            self.assertEqual(7, len(result))
            self.assertEqual((False, status), result[4:6])
            if mode == "skip":
                self.assertEqual((None, None, 0, 0), result[:4])
            else:
                self.assertTrue(torch.equal(torch.zeros((1, 64, 64, 3)), result[0]))
                self.assertTrue(torch.equal(torch.zeros((1, 64, 64)), result[1]))
                self.assertEqual((64, 64), result[2:4])


class AdvancedImageLoaderContractTests(_LoaderCase):
    def test_schema_matches_the_contract(self):
        text = CONTRACT_PATH.read_text(encoding="utf-8")
        self.assertIsNone(FORBIDDEN_PUBLIC_TEXT.search(text))
        expected = json.loads(text)["node"]
        self.put("b.png", b"")
        self.put("a.JPG", b"")
        self.put("notes.txt", b"")
        self.put("nested/c.png", b"")
        input_types = self.node_class.INPUT_TYPES()

        self.assertEqual(["required", "optional", "hidden"], list(input_types))
        self.assertEqual(expected["hidden"], input_types["hidden"])
        for group in ("required", "optional"):
            self.assertEqual([item["name"] for item in expected[group]], list(input_types[group]))
            for item in expected[group]:
                with self.subTest(input=item["name"]):
                    kind, options = input_types[group][item["name"]]
                    self.assertEqual(item["options"], options)
                    self.assertTrue(options["tooltip"].strip())
                    self.assertEqual(item["type"], kind if isinstance(kind, str) else "COMBO")
                    if "choices" in item:
                        self.assertEqual(item["choices"], kind)
        self.assertEqual(["", "a.JPG", "b.png"], input_types["required"]["image"][0])

        self.assertEqual(expected["output_types"], list(self.node_class.RETURN_TYPES))
        self.assertEqual(expected["output_names"], list(self.node_class.RETURN_NAMES))
        self.assertEqual(7, len(self.node_class.OUTPUT_TOOLTIPS))
        for status in ("ok", *json.loads(text)["warnings"]):
            self.assertIn(status, self.node_class.OUTPUT_TOOLTIPS[5])
        self.assertEqual("load_image", self.node_class.FUNCTION)
        self.assertEqual("ComfyUI Text Processor/Image", self.node_class.CATEGORY)
        self.assertFalse(getattr(self.node_class, "OUTPUT_NODE", False))
        self.assertEqual({"TP_AdvancedImageLoader": self.node_class}, self.module.NODE_CLASS_MAPPINGS)
        self.assertEqual(
            {"TP_AdvancedImageLoader": "Advanced Image Loader"}, self.module.NODE_DISPLAY_NAME_MAPPINGS
        )

    def test_outputs_match_base64_to_image(self):
        base = importlib.import_module("base64_image").Base64ToImage
        # The loader appends filename; the six outputs before it stay those of Base64 to Image.
        self.assertEqual(base.RETURN_TYPES, self.node_class.RETURN_TYPES[:6])
        self.assertEqual(base.RETURN_NAMES, self.node_class.RETURN_NAMES[:6])

    def test_empty_choice_is_first_without_any_file_or_folder(self):
        self.assertEqual([""], self.node_class.INPUT_TYPES()["required"]["image"][0])
        self.folders["input"] = self.root / "missing"
        self.assertEqual([""], self.node_class.INPUT_TYPES()["required"]["image"][0])

    def test_one_bad_entry_does_not_empty_the_list(self):
        def entry(name, result):
            item = mock.Mock()
            item.name = name
            item.is_file.side_effect = [result]
            return item

        names = ("a.png", "b.apng", "c.JFIF", "d.jpe", "e.dib", "f.mpo", "g.tif")
        entries = [entry(name, True) for name in reversed(names)]
        entries += [entry("loop.png", PermissionError("denied")), entry("gone.png", False), entry("x:y.png", True)]
        scan = mock.MagicMock()
        scan.__enter__.return_value = iter(entries)
        with mock.patch("os.scandir", return_value=scan):
            self.assertEqual(["", *names], self.node_class.INPUT_TYPES()["required"]["image"][0])

    def test_keyword_defaults_match_the_widget_defaults(self):
        parameters = inspect.signature(self.node_class.load_image).parameters
        input_types = self.node_class.INPUT_TYPES()
        for group in ("required", "optional"):
            for name, (_kind, options) in input_types[group].items():
                self.assertEqual(options["default"], parameters[name].default, name)

    def test_validation_names_only_the_image_input(self):
        specification = inspect.getfullargspec(self.node_class.VALIDATE_INPUTS)
        self.assertEqual(["cls", "image"], specification.args)
        self.assertIsNone(specification.varkw)
        for image in ("", "gone.png", "nested/a.png", "../a.png", None):
            self.assertIs(True, self.node_class.VALIDATE_INPUTS(image))
        self.assertIs(True, self.node_class.VALIDATE_INPUTS())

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
        source = (ROOT / "advanced_image_loader.py").read_bytes()
        validator.validate_registry_scan_surface("advanced_image_loader.py", source)
        text = source.decode("utf-8")
        for forbidden in ("compile(", "exec(", "eval(", "socket", "urllib", "requests", "http", "subprocess"):
            self.assertNotIn(forbidden, text)
        for forbidden in ("reference/", ".planning"):
            self.assertNotIn(forbidden, text)


class AdvancedImageLoaderLoadTests(_LoaderCase):
    def test_base64_mode_equals_base64_to_image(self):
        base = importlib.import_module("base64_image")
        valid = base64.b64encode(_image_bytes(_picture())).decode("ascii")
        texts = (
            valid,
            f"data:image/png;base64,{valid}",
            valid.rstrip("="),
            "\n".join(valid[start:start + 20] for start in range(0, len(valid), 20)),
            "",
            "   ",
            None,
            7,
            "not base64!",
            "data:text/plain;base64,AAAA",
            "AAAA",
            valid[: len(valid) // 2 // 4 * 4],
        )
        for text in texts:
            for mode in (*MODES, "other"):
                with self.subTest(text=str(text)[:24], mode=mode):
                    with self.assertLogs(level=logging.WARNING):
                        logging.getLogger("anchor").warning("one record, so that success is allowed")
                        expected = base.Base64ToImage().base64_to_image(text, mode)
                        actual = self.node.load_image("base64", "ignored.png", text, mode)
                    self.assert_same_result(expected, actual)

    def test_upload_equals_the_base64_result_of_the_same_bytes(self):
        rgba = _picture().convert("RGBA")
        rgba.putalpha(Image.fromarray(np.array([[0, 128, 255], [10, 20, 30]], dtype=np.uint8)))
        exif = Image.Exif()
        exif[0x0112] = 6
        sixteen = Image.fromarray(np.array([[0, 1000], [40000, 65535]], dtype=np.uint16))
        files = {
            "plain.png": _image_bytes(_picture()),
            "alpha.png": _image_bytes(rgba),
            "sixteen.png": _image_bytes(sixteen),
            "turned.jpg": _image_bytes(_picture(4, 2), "JPEG", exif=exif),
            "moving.gif": _image_bytes(
                _picture(), "GIF", save_all=True, append_images=[_picture(offset=90)], duration=50
            ),
            "lossless.webp": _image_bytes(_picture(), "WEBP", lossless=True),
            "plain.bmp": _image_bytes(_picture(), "BMP"),
            "plain.tiff": _image_bytes(_picture(), "TIFF"),
        }
        for name, data in files.items():
            with self.subTest(name=name):
                self.put(name, data)
                uploaded = self.load_ok(input_mode="upload", image=name)
                decoded = self.load_ok(input_mode="base64", base64_text=base64.b64encode(data).decode("ascii"))
                self.assert_same_result(decoded, uploaded)
        self.assertEqual((2, 4), self.load_ok(input_mode="upload", image="turned.jpg")[2:4])

    def test_subfolders_and_folder_suffixes_read_the_right_file(self):
        for number, folder in enumerate(("input", "output", "temp")):
            self.put("same.png", _image_bytes(_picture(width=3 + number)), folder)
        self.put("nested/deep.png", _image_bytes(_picture(width=9)))
        cases = {
            "same.png": 3,
            "same.png [input]": 3,
            "same.png [output]": 4,
            "same.png [temp]": 5,
            "nested/deep.png": 9,
            "./nested//deep.png": 9,
            "nested/deep.png [input]": 9,
        }
        for name, width in cases.items():
            with self.subTest(name=name):
                self.assertEqual(width, self.load_ok(input_mode="upload", image=name)[2])

    def test_the_input_of_the_other_mode_is_ignored(self):
        self.put("small.png", _image_bytes(_picture(width=3)))
        text = base64.b64encode(_image_bytes(_picture(width=8))).decode("ascii")
        for other in ("", "not base64!", text, None):
            self.assertEqual(3, self.load_ok(input_mode="upload", image="small.png", base64_text=other)[2])
        for other in ("", "gone.png", "../x.png", "small.png", None):
            self.assertEqual(8, self.load_ok(input_mode="base64", image=other, base64_text=text)[2])

    def test_unusable_files_give_their_status(self):
        (self.input_dir / "folder.png").mkdir()
        self.put("corrupt.png", b"\x89PNG\r\n\x1a\nbroken")
        self.put("empty.png", b"")
        self.put("vector.svg", b'<svg xmlns="x" width="1" height="1"/>')
        cases = {
            "": "empty",
            "gone.png": "file_not_found",
            "folder.png": "file_not_found",
            "nested/": "file_not_found",
            "[output]": "file_not_found",
            "corrupt.png": "invalid_image",
            "empty.png": "invalid_image",
            "vector.svg": "invalid_image",
        }
        for name, status in cases.items():
            with self.subTest(name=name):
                self.assert_failure(status, input_mode="upload", image=name)

    def test_unreadable_file_is_reported_as_not_found(self):
        self.put("locked.png", _image_bytes(_picture()))
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            result = self.node.load_image("upload", "locked.png")
        self.assertEqual("file_not_found", result[5])

    def test_byte_and_pixel_limits(self):
        data = _image_bytes(_picture())
        self.put("limit.png", data)
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", len(data)):
            self.load_ok(input_mode="upload", image="limit.png")
        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", len(data) - 1):
            self.assert_failure("too_large", input_mode="upload", image="limit.png")
        with mock.patch.object(importlib.import_module("base64_image"), "MAX_PIXELS", 5):
            self.assert_failure("pixel_limit", input_mode="upload", image="limit.png")

    def test_a_large_file_is_never_read_whole(self):
        self.put("large.png", b"x" * 5000)
        sizes = []
        real_open = open

        def recording_open(*args, **kwargs):
            stream = real_open(*args, **kwargs)
            read = stream.read
            wrapper = mock.MagicMock(wraps=stream)
            wrapper.__enter__.return_value = wrapper
            wrapper.__exit__.side_effect = lambda *_: stream.close()
            wrapper.read.side_effect = lambda size=-1: sizes.append(size) or read(size)
            return wrapper

        with mock.patch.object(self.module, "MAX_IMAGE_BYTES", 100):
            with mock.patch("builtins.open", side_effect=recording_open):
                result = self.node.load_image("upload", "large.png")
        self.assertEqual("too_large", result[5])
        self.assertEqual([101], sizes)

    def test_never_raises(self):
        odd = (None, 0, 1.5, True, [], ["a.png"], {}, b"a.png", "\ud800.png", "a" * 5000, object())
        for value in odd:
            for inputs in (
                {"input_mode": "upload", "image": value},
                {"input_mode": "base64", "base64_text": value},
                {"input_mode": value},
                {"on_failure": value},
            ):
                with self.subTest(value=str(value)[:20], inputs=list(inputs)):
                    result = self.node.load_image(**inputs)
                    self.assertEqual((None, None, 0, 0, False), result[:5])
        self.put("ok.png", _image_bytes(_picture()))
        for target, name in ((self.module.torch, "from_numpy"), (self.module, "_pixels_from_bytes")):
            for error in (RuntimeError(CANARY), MemoryError()):
                with mock.patch.object(target, name, side_effect=error):
                    self.assert_failure("error", input_mode="upload", image="ok.png")

    def test_interrupts_are_not_swallowed(self):
        self.put("ok.png", _image_bytes(_picture()))
        with mock.patch.object(self.module, "_pixels_from_bytes", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.node.load_image("upload", "ok.png")

    def test_warnings_are_static_and_content_free(self):
        self.assertEqual(_contract()["warnings"], self.module._WARNINGS)
        for warning in self.module._WARNINGS.values():
            self.assertTrue(warning.startswith("[Advanced Image Loader] "))
        self.assert_failure("file_not_found", input_mode="upload", image=f"{CANARY}.png")
        self.assert_failure("invalid_base64", input_mode="base64", base64_text=f"{CANARY}!")


class AdvancedImageLoaderContainmentTests(_LoaderCase):
    def setUp(self):
        super().setUp()
        self.secret = self.root / "secret.png"
        self.secret.write_bytes(_image_bytes(_picture()))
        self.put("inside.png", _image_bytes(_picture()))

    def text_refused_names(self):
        names = [
            "..",
            "../secret.png",
            "..\\secret.png",
            "nested/../../secret.png",
            "nested\\..\\..\\secret.png",
            ".. /secret.png",
            "... /secret.png",
            ".../secret.png",
            " ../secret.png",
            "/secret.png",
            "\\secret.png",
            "C:/secret.png",
            "C:\\secret.png",
            "C:secret.png",
            "//host.invalid/share/secret.png",
            "\\\\host.invalid\\share\\secret.png",
            "/\\host.invalid/share/secret.png",
            "\\\\?\\C:\\secret.png",
            "\\\\.\\C:\\secret.png",
            "inside.png\0.txt",
            self.secret.as_posix(),
            str(self.secret),
        ]
        if os.name == "nt":
            names += ["inside.png:stream", "nested/inside.png::$DATA"]
        return names + [f"{name} [{folder}]" for name in names for folder in ("input", "output", "temp")]

    def test_escaping_names_are_refused_before_any_file_system_call(self):
        for name in self.text_refused_names():
            with self.subTest(name=name):
                patchers = [
                    mock.patch(target, side_effect=AssertionError("file system used"))
                    for target in (
                        "os.path.realpath", "os.path.isfile", "os.path.exists", "os.path.abspath",
                        "os.stat", "os.lstat", "builtins.open",
                    )
                ]
                with mock.patch.object(self.module.logger, "warning") as warning:
                    spies = [patcher.start() for patcher in patchers]
                    try:
                        result = self.node.load_image("upload", name)
                        changed = self.node_class.IS_CHANGED("upload", name)
                    finally:
                        for patcher in reversed(patchers):
                            patcher.stop()
                self.assertEqual((None, None, 0, 0, False, "file_not_found", ""), result)
                self.assertEqual("file_not_found", changed)
                self.assertFalse([spy for spy in spies if spy.called])
                warning.assert_called_once_with(self.module._WARNINGS["file_not_found"])

    def test_text_check_on_every_platform(self):
        refused = self.module._is_refused_by_text
        for platform in ("nt", "posix"):
            with mock.patch.object(self.module.os, "name", platform):
                answers = [refused(name) for name in ("C:secret.png", "C:/secret.png", "\\\\host\\share\\x.png")]
                ordinary = [refused(name) for name in ("a.png", "nested/a b.png", "./a..b.png", "nested//a.png")]
                stream = refused("inside.png:stream")
            with self.subTest(platform=platform):
                self.assertEqual([True] * 3, answers)
                self.assertEqual([False] * 4, ordinary)
                self.assertEqual(platform == "nt", stream)

    def test_refused_and_missing_names_give_the_same_answer(self):
        for name in ("../secret.png", str(self.secret), "gone.png", "../gone.png"):
            with self.subTest(name=name):
                self.assert_failure("file_not_found", input_mode="upload", image=name)

    def test_link_out_of_the_folder_is_refused(self):
        external = self.root / "external"
        external.mkdir()
        (external / "secret.png").write_bytes(self.secret.read_bytes())
        try:
            _link_directory(external, self.input_dir / "link")
        except OSError as error:
            self.skipTest(f"directory links cannot be created here: {type(error).__name__}")
        self.assertTrue((self.input_dir / "link" / "secret.png").is_file())
        self.assert_failure("file_not_found", input_mode="upload", image="link/secret.png")

    def test_a_sibling_folder_with_the_same_prefix_is_outside(self):
        sibling = self.root / "input_private"
        sibling.mkdir()
        (sibling / "secret.png").write_bytes(self.secret.read_bytes())
        # The text check already refuses the only spelling; the second check must hold on its own too.
        with mock.patch.object(self.module, "_is_refused_by_text", return_value=False):
            for name in ("../input_private/secret.png", "../secret.png", str(self.secret)):
                with self.subTest(name=name):
                    self.assert_failure("file_not_found", input_mode="upload", image=name)

    @unittest.skipUnless(os.name == "nt", "device names exist only on Windows")
    def test_windows_device_names_are_not_read(self):
        for name in ("CON", "NUL", "nested/NUL", "aux.png", "COM1"):
            with self.subTest(name=name):
                self.assert_failure("file_not_found", input_mode="upload", image=name)


class AdvancedImageLoaderChangeTests(_LoaderCase):
    def test_a_replaced_file_changes_the_value(self):
        self.put("a.png", b"one")
        first = self.node_class.IS_CHANGED("upload", "a.png", "", "skip")
        self.assertEqual(first, self.node_class.IS_CHANGED("upload", "a.png", "", "skip"))
        self.put("a.png", b"two")
        self.assertNotEqual(first, self.node_class.IS_CHANGED("upload", "a.png", "", "skip"))

    def test_base64_mode_is_constant_and_reads_no_file(self):
        with mock.patch.object(self.module, "_read_upload", side_effect=AssertionError("file read")):
            values = {
                self.node_class.IS_CHANGED("base64", image, text)
                for image in ("", "a.png", None) for text in ("", "AAAA", None)
            }
        self.assertEqual(1, len(values))

    def test_linked_inputs_always_run_again(self):
        self.assertTrue(math.isnan(self.node_class.IS_CHANGED("upload", None)))
        self.assertTrue(math.isnan(self.node_class.IS_CHANGED(None, "a.png")))

    def test_failures_give_their_status_and_never_raise(self):
        self.assertEqual("empty", self.node_class.IS_CHANGED("upload", ""))
        self.assertEqual("file_not_found", self.node_class.IS_CHANGED("upload", "gone.png"))
        self.assertEqual("file_not_found", self.node_class.IS_CHANGED("upload", "../a.png"))
        with mock.patch.object(self.module, "_read_upload", side_effect=RuntimeError("boom")):
            self.assertTrue(math.isnan(self.node_class.IS_CHANGED("upload", "a.png")))


if __name__ == "__main__":
    unittest.main()
