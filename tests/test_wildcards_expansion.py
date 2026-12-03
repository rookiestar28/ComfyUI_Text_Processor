import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


if "folder_paths" not in sys.modules:
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.base_path = tempfile.gettempdir()
    sys.modules["folder_paths"] = folder_paths

import wildcards


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "wildcard_expansion_characterization_v1.json"
TIMEOUT_SECONDS = 10
EXPECTED_MAX_CHARS = 65536

CHARACTERIZATION_FILES = {
    "colors": "red\nblue\n{green|teal}\n__shade__ violet",
    "shade": "dark\nlight\n\n  pale  ",
    "scene": "__colors__ sky\n{__colors__|plain} wall\n{a|b} and {c|d|e}",
    "nested/animal": "cat\n{dog|wolf}\n__colors__ fox",
    "empty": "",
    **{f"chain/c{index}": f"__chain/c{index + 1}__ step{index}" for index in range(49)},
    "chain/c49": "end",
}
CHARACTERIZATION_TEXTS = [
    "{a|b|c}",
    "{x|{y|z}}",
    "__scene__",
    "__nested/animal__ and __colors__ and __colors__",
    "__missing__ and __empty__",
    "plain text",
    "{__colors__|__shade__} __scene__",
    "__chain/c0__",
    "",
]
CHARACTERIZATION_SEEDS = [0, 1, 7, 12345, -969, 0xFFFFFFFFFFFFFFFF]
NODE_SELECTIONS = ["None", "colors", "nested/animal", "Random", "chain/c45"]

CYCLIC_FILES = {
    "loop": "{__loop__|__loop__}",
    "ping": "{__pong__|__pong__}",
    "pong": "{__ping__|__ping__}",
    "fan": "__fan__ __fan__ __fan__ __fan__ __fan__",
    "once": "{__once__}",
}

# Runs one expansion in a child process so a hang becomes a timeout, never a stuck suite.
CHILD = r"""
import json, sys, time, types
repo, base, text, seed = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
folder_paths = types.ModuleType("folder_paths")
folder_paths.base_path = base
sys.modules["folder_paths"] = folder_paths
sys.path.insert(0, repo)
import wildcards
started = time.perf_counter()
first = wildcards.process_wildcard_syntax(text, seed)
second = wildcards.process_wildcard_syntax(text, seed)
print(json.dumps({"output": first, "repeat_equal": first == second,
                  "seconds": time.perf_counter() - started}))
"""


def write_files(root, files):
    for name, content in files.items():
        path = Path(root) / "wildcards" / (name + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def characterization_outputs(base):
    """Outputs of every characterization case; the fixture holds the pre-fix values."""
    outputs = {}
    with patch.object(wildcards.folder_paths, "base_path", str(base), create=True):
        for text in CHARACTERIZATION_TEXTS:
            for seed in CHARACTERIZATION_SEEDS:
                outputs[f"syntax|{seed}|{text}"] = wildcards.process_wildcard_syntax(text, seed)
        for seed in CHARACTERIZATION_SEEDS[:4]:
            outputs[f"options|{seed}"] = wildcards.process_random_options("{a|b} {__colors__|c}", seed)
            outputs[f"files|{seed}"] = wildcards.find_and_replace_wildcards("__colors__ __scene__", seed)
        node = wildcards.WildcardsNode()
        for seed in CHARACTERIZATION_SEEDS[:4]:
            kwargs = {}
            for slot in range(1, 8):
                kwargs[f"prompt_{slot}"] = CHARACTERIZATION_TEXTS[slot % len(CHARACTERIZATION_TEXTS)]
                kwargs[f"wildcard_{slot}"] = NODE_SELECTIONS[slot % len(NODE_SELECTIONS)]
            outputs[f"node|{seed}"] = node.process(seed, **kwargs)[0]
    return outputs


def run_child(base, text, seed=3):
    completed = subprocess.run(
        [sys.executable, "-I", "-c", CHILD, str(REPO_ROOT), str(base), text, str(seed)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_SECONDS, check=True,
    )
    return json.loads(completed.stdout)


class WildcardExpansionCharacterizationTests(unittest.TestCase):
    def test_non_cyclic_outputs_match_the_pre_fix_characterization(self):
        expected = json.loads(FIXTURE.read_text(encoding="utf-8"))["outputs"]
        with tempfile.TemporaryDirectory() as tmp:
            write_files(tmp, CHARACTERIZATION_FILES)
            actual = characterization_outputs(tmp)
        self.assertEqual(sorted(expected), sorted(actual))
        for key, value in expected.items():
            with self.subTest(case=key):
                self.assertEqual(value, actual[key])

    def test_unreadable_and_non_utf8_files_keep_their_literal_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "wildcards"
            root.mkdir()
            (root / "bad.txt").write_bytes(b"\xff\xfe\x00not utf-8\xc3")
            (root / "folder.txt").mkdir()
            with patch.object(wildcards.folder_paths, "base_path", tmp, create=True):
                self.assertEqual("x __bad__ y", wildcards.process_wildcard_syntax("x __bad__ y", 1))
                self.assertEqual("__folder__", wildcards.process_wildcard_syntax("__folder__", 1))


class WildcardExpansionBoundsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        write_files(self.base, CYCLIC_FILES)

    def assert_bounded(self, text):
        try:
            result = run_child(self.base, text)
        except subprocess.TimeoutExpired:
            self.fail(f"expansion of {text!r} did not finish within {TIMEOUT_SECONDS} s")
        self.assertTrue(result["repeat_equal"], "same seed must give the same output")
        self.assertLessEqual(len(result["output"]), len(text) + EXPECTED_MAX_CHARS)
        return result

    def test_single_self_reference_control(self):
        self.assert_bounded("__once__")

    def test_branching_self_reference_is_bounded(self):
        self.assert_bounded("__loop__")

    def test_mutual_recursion_is_bounded(self):
        self.assert_bounded("__ping__ and {__pong__|x}")

    def test_five_way_fan_out_is_bounded(self):
        self.assert_bounded("__fan__")

    def test_limits_are_named_constants(self):
        self.assertEqual(1000, wildcards.MAX_WILDCARD_EXPANSIONS)
        self.assertEqual(EXPECTED_MAX_CHARS, wildcards.MAX_WILDCARD_EXPANSION_CHARS)

    def test_limit_keeps_literal_tokens_deterministically(self):
        with patch.object(wildcards.folder_paths, "base_path", str(self.base), create=True), \
                patch.object(wildcards, "MAX_WILDCARD_EXPANSIONS", 3):
            first = wildcards.process_wildcard_syntax("__fan__", 9)
            self.assertEqual(first, wildcards.process_wildcard_syntax("__fan__", 9))
            self.assertIn("__fan__", first)
        with patch.object(wildcards.folder_paths, "base_path", str(self.base), create=True), \
                patch.object(wildcards, "MAX_WILDCARD_EXPANSION_CHARS", 10):
            self.assertEqual("__loop__", wildcards.process_wildcard_syntax("__loop__", 9))


if __name__ == "__main__":
    unittest.main()
