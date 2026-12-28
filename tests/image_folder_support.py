"""Test support: a folder_paths stub on temporary folders and nodes imported for a given folder variable."""

import importlib
import os
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

VARIABLE = "TEXT_PROCESSOR_IMAGE_FOLDERS"


def link_directory(target, link):
    """Creates a directory link; Windows falls back to a junction, which needs no privilege."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def make_folder_paths(root):
    """Returns (stub, folders). Its two name helpers behave as ComfyUI 0.22.3: a plain join."""
    folders = {name: Path(root) / name for name in ("input", "output", "temp")}
    for folder in folders.values():
        folder.mkdir(exist_ok=True)

    def annotated_filepath(name):
        # Same rule as ComfyUI: one separator character before the suffix is dropped with it.
        for folder in ("output", "input", "temp"):
            suffix = f"[{folder}]"
            if name.endswith(suffix):
                return name[: -len(suffix) - 1], str(folders[folder])
        return name, None

    def joined(name):
        rest, base = annotated_filepath(name)
        return os.path.join(base or str(folders["input"]), rest)

    stub = types.ModuleType("folder_paths")
    stub.get_input_directory = lambda: str(folders["input"])
    stub.get_output_directory = lambda: str(folders["output"])
    stub.get_temp_directory = lambda: str(folders["temp"])
    stub.get_filename_list = lambda _category: []
    stub.annotated_filepath = annotated_filepath
    stub.get_annotated_filepath = joined
    stub.exists_annotated_filepath = lambda name: os.path.exists(joined(name))
    return stub, folders


def use_modules(testcase, stub, *names, registered=()):
    """Installs the stub and imports the modules anew with the variable set to the registered folders.

    Every module is dropped again after the test, so no later test sees this stub or this variable. The list file is
    a path in an empty temporary folder; a test writes it there when it wants one.
    """
    fresh = ("image_folders", *names)
    previous = sys.modules.get("folder_paths")

    def restore():
        for name in fresh:
            sys.modules.pop(name, None)
        if previous is None:
            sys.modules.pop("folder_paths", None)
        else:
            sys.modules["folder_paths"] = previous

    sys.modules["folder_paths"] = stub
    for name in fresh:
        sys.modules.pop(name, None)
    testcase.addCleanup(restore)
    value = os.pathsep.join(str(folder) for folder in registered)
    list_folder = tempfile.TemporaryDirectory()
    testcase.addCleanup(list_folder.cleanup)
    with mock.patch.dict(os.environ, {VARIABLE: value}):
        folders = importlib.import_module("image_folders")
        # CRITICAL: no test may read a real image_folders.txt in the developer's pack folder.
        folders.LIST_FILE = os.path.join(list_folder.name, "image_folders.txt")
        return [importlib.import_module(name) for name in names]
