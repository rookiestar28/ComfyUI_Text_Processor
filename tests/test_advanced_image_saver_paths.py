import contextlib
import io
import os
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


ABSOLUTE_PATH_MESSAGE = (
    "[AdvancedImageSaver] Absolute output paths are not supported; "
    "saving to the ComfyUI output directory."
)


def _link_directory(target, link):
    """Creates a directory link; Windows falls back to a junction, which needs no privilege."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


class AdvancedImageSaverPathTests(unittest.TestCase):
    def save(self, node, output_path, **overrides):
        kwargs = {
            "output_path": output_path,
            "filename_prefix": "path_test",
            "show_previews": "true",
            "metadata_mode": "none",
            "extension": "png",
        }
        kwargs.update(overrides)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            result = node.save_images(torch.zeros((1, 2, 2, 3), dtype=torch.float32), **kwargs)
        return result, printed.getvalue()

    def make_node(self, output_dir):
        node = AdvancedImageSaver()
        node.output_dir = str(output_dir)
        return node

    def test_relative_output_path_stays_under_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)

            resolved = Path(node.resolve_output_folder("nested/results"))

            self.assertEqual(resolved, output_dir / "nested" / "results")

    def test_traversal_output_path_falls_back_to_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)

            resolved = Path(node.resolve_output_folder("../escape"))

            self.assertEqual(resolved, output_dir.resolve())

    def test_absolute_output_path_is_never_honored(self):
        for option in ({"allow_absolute_output_path": "true"}, {"allow_absolute_output_path": "false"}, {}):
            with self.subTest(option=option), tempfile.TemporaryDirectory() as tmp:
                output_dir = Path(tmp) / "output"
                external_dir = Path(tmp) / "external"
                node = self.make_node(output_dir)

                result, printed = self.save(node, str(external_dir), **option)

                files = result["result"][1]
                self.assertEqual(1, len(files))
                self.assertEqual(output_dir.resolve(), Path(files[0]).parent.resolve())
                self.assertTrue(Path(files[0]).is_file())
                self.assertFalse(external_dir.exists())
                self.assertEqual(1, printed.count(ABSOLUTE_PATH_MESSAGE))
                self.assertNotIn(str(external_dir), printed)

    def test_absolute_path_inside_output_uses_the_output_directory_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)

            result, _printed = self.save(node, str(output_dir / "nested"), allow_absolute_output_path="true")

            self.assertEqual(output_dir.resolve(), Path(result["result"][1][0]).parent.resolve())
            self.assertFalse((output_dir / "nested").exists())

    def test_escaping_path_forms_stay_inside_output(self):
        forms = ["..", "../escape", "nested/../../escape", "/rooted/escape", "//host.invalid/share/escape"]
        if os.name == "nt":
            forms += [
                "\\\\host.invalid\\share\\escape",
                "\\\\?\\C:\\escape",
                "\\rooted_escape",
                "C:drive_relative_escape",
                "nested\\..\\..\\escape",
            ]
        for form in forms:
            with self.subTest(form=form), tempfile.TemporaryDirectory() as tmp:
                output_dir = Path(tmp) / "output"
                node = self.make_node(output_dir)

                with contextlib.redirect_stdout(io.StringIO()):
                    resolved = Path(node.resolve_output_folder(form)).resolve()

                self.assertTrue(resolved.is_relative_to(output_dir.resolve()), form)
                self.assertFalse((Path(tmp) / "escape").exists())

    def test_network_path_is_refused_before_any_file_system_call(self):
        forms = ["//host.invalid/share/escape"]
        if os.name == "nt":
            forms.append("\\\\host.invalid\\share\\escape")
        for form in forms:
            with self.subTest(form=form), tempfile.TemporaryDirectory() as tmp:
                node = self.make_node(Path(tmp) / "output")
                resolved_names = []
                real = os.path.realpath

                def recording_realpath(path, *args, **kwargs):
                    resolved_names.append(str(path))
                    return real(path, *args, **kwargs)

                with mock.patch("os.path.realpath", side_effect=recording_realpath):
                    with contextlib.redirect_stdout(io.StringIO()):
                        node.resolve_output_folder(form)

                self.assertTrue(resolved_names)
                self.assertFalse([name for name in resolved_names if "host.invalid" in name])

    def test_link_out_of_output_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            external_dir = Path(tmp) / "external"
            output_dir.mkdir()
            external_dir.mkdir()
            try:
                _link_directory(external_dir, output_dir / "link")
            except OSError as error:
                self.skipTest(f"directory links cannot be created here: {type(error).__name__}")
            node = self.make_node(output_dir)

            result, _printed = self.save(node, "link", allow_absolute_output_path="true")

            self.assertEqual([], list(external_dir.iterdir()))
            self.assertEqual(output_dir.resolve(), Path(result["result"][1][0]).parent.resolve())

    def test_retired_option_keeps_its_slot(self):
        required = AdvancedImageSaver.INPUT_TYPES()["required"]
        self.assertEqual("allow_absolute_output_path", list(required)[2])

        choices, options = required["allow_absolute_output_path"]
        self.assertEqual(["false", "true"], list(choices))
        self.assertIs(True, options.get("hidden"))
        self.assertTrue(options["tooltip"].startswith("Retired"))

    def test_retired_option_has_no_effect(self):
        outcomes = []
        for option in ({"allow_absolute_output_path": "true"}, {"allow_absolute_output_path": "false"}, {}):
            with tempfile.TemporaryDirectory() as tmp:
                output_dir = Path(tmp) / "output"
                result, printed = self.save(self.make_node(output_dir), "nested", **option)
                files = [
                    Path(name).resolve().relative_to(output_dir.resolve()).as_posix()
                    for name in result["result"][1]
                ]
                outcomes.append((files, result["ui"]["images"], printed.replace(str(Path(tmp).resolve()), "")))
        self.assertEqual(["nested/path_test_0001.png"], outcomes[0][0])
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0], outcomes[2])

    def test_filename_prefix_is_sanitized_as_single_filename_segment(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)

            self.assertEqual(node.sanitize_filename_prefix("../bad/name:01"), "_bad_name01")

    def test_save_images_sanitizes_prefix_before_writing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)
            image = torch.zeros((1, 2, 2, 3), dtype=torch.float32)

            result = node.save_images(
                image,
                output_path=".",
                filename_prefix="../bad/name",
                show_previews="false",
                metadata_mode="none",
                extension="png",
            )

            output_files = result["result"][1]
            self.assertEqual(1, len(output_files))
            saved_path = Path(output_files[0])
            self.assertEqual(saved_path.parent, output_dir.resolve())
            self.assertIn("_bad_name", saved_path.name)

    def test_preview_payload_is_kept_for_output_directory_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)
            image = torch.zeros((1, 2, 2, 3), dtype=torch.float32)

            result = node.save_images(
                image,
                output_path="nested",
                filename_prefix="preview",
                show_previews="true",
                metadata_mode="none",
                extension="png",
            )

            images = result["ui"]["images"]
            self.assertEqual(1, len(images))
            self.assertEqual("nested", images[0]["subfolder"])
            self.assertEqual("output", images[0]["type"])
            self.assertNotIn("..", Path(images[0]["subfolder"]).parts)

    def test_absolute_path_save_keeps_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "output"
            node = self.make_node(output_dir)

            result, _printed = self.save(
                node, str(Path(tmp) / "external"), allow_absolute_output_path="true"
            )

            self.assertEqual(
                [{"filename": "path_test_0001.png", "subfolder": "", "type": "output"}],
                result["ui"]["images"],
            )


if __name__ == "__main__":
    unittest.main()
