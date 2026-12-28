"""The six lists of product modules must name exactly the Python files of the root folder."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOPS = ("tests/TEST_SOP.md", "tests/E2E_TESTING_SOP.md")
HOOK = ".pre-commit-config.yaml"
INVENTORY_HEADING = "## Product Module Set"

# A module in the root folder: a bare file name, so that tests/x.py or a path in prose does not count.
_MODULE = re.compile(r"(?<![\w./\\-])\w+\.py(?![\w.])")
_FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
# One command with its continuation lines: a backtick (PowerShell) or a backslash (Bash) ends a line.
_COMMAND = re.compile(r"^(?:conda run -n \S+ )?python -m py_compile(?:[^\n]*[`\\]\n)*[^\n]*", re.MULTILINE)


def _text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def root_modules():
    return {path.name for path in ROOT.glob("*.py")}


def differences(listed, modules):
    """What keeps a list from naming every module once; empty when it does."""
    found = []
    if modules - set(listed):
        found.append(f"missing: {sorted(modules - set(listed))}")
    if set(listed) - modules:
        found.append(f"no such module: {sorted(set(listed) - modules)}")
    twice = sorted({name for name in listed if listed.count(name) > 1})
    if twice:
        found.append(f"named twice: {twice}")
    return "; ".join(found)


def hook_lists():
    hook = _text(HOOK).split("- id: python-compile-product-modules")[1:]
    block = hook[0].split("- id: ")[0] if hook else ""
    return [_MODULE.findall(line) for line in re.findall(r"entry: python -m py_compile([^\n]*)", block)]


def command_lists(name):
    return [_MODULE.findall(command) for command in _COMMAND.findall(_text(name))]


def inventory_lists():
    section = _text(SOPS[0]).split(f"\n{INVENTORY_HEADING}\n")[1:]
    body = section[0].split("\n## ")[0] if section else ""
    return [_MODULE.findall(block) for block in _FENCE.findall(body)]


class CompileListTests(unittest.TestCase):
    def assert_lists(self, label, expected_count, lists):
        # The count comes first: a renamed command or heading must not leave nothing to compare.
        self.assertEqual(expected_count, len(lists), f"{label}: found {len(lists)} lists")
        modules = root_modules()
        for number, listed in enumerate(lists, 1):
            with self.subTest(source=label, list=number):
                self.assertEqual("", differences(listed, modules), f"{label}, list {number}")

    def test_the_pre_commit_hook_compiles_every_module(self):
        self.assert_lists(HOOK, 1, hook_lists())

    def test_the_test_sop_commands_compile_every_module(self):
        self.assert_lists(SOPS[0], 2, command_lists(SOPS[0]))

    def test_the_e2e_sop_commands_compile_every_module(self):
        self.assert_lists(SOPS[1], 2, command_lists(SOPS[1]))

    def test_the_test_sop_inventory_names_every_module(self):
        self.assert_lists(f"{SOPS[0]} inventory", 1, inventory_lists())

    def test_an_extra_a_missing_and_a_repeated_name_are_reported(self):
        modules = {"a.py", "b.py"}
        self.assertEqual("", differences(["a.py", "b.py"], modules))
        self.assertEqual("missing: ['c.py']", differences(["a.py", "b.py"], modules | {"c.py"}))
        self.assertEqual("no such module: ['b.py']", differences(["a.py", "b.py"], {"a.py"}))
        self.assertEqual("named twice: ['a.py']", differences(["a.py", "a.py", "b.py"], modules))


if __name__ == "__main__":
    unittest.main()
