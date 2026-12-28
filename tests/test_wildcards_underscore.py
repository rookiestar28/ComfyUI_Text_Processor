"""Wildcard names with underscores, and unchanged output when no such file is involved."""

import random
import re
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

if "folder_paths" not in sys.modules:
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.base_path = tempfile.gettempdir()
    sys.modules["folder_paths"] = folder_paths

import wildcards

SEEDS = (0, 1, 7, 12345, 0xFFFFFFFFFFFFFFFF)


def previous_find_and_replace(prompt, offset_seed, debug=False, recursion_depth=0, *, _budget=None):
    """The function of release 1.10.0, kept here as the reference for unchanged output."""
    if recursion_depth > 10:
        return prompt
    budget = _budget if _budget is not None else wildcards._ExpansionBudget()
    count = 0

    def replacement(match):
        nonlocal count
        if not budget.take_step():
            return match.group(0)
        file_path = wildcards.resolve_wildcard_path(match.group(1))
        if not file_path:
            return match.group(0)
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                lines = [line.strip() for line in handle.readlines() if line.strip()]
        except (OSError, UnicodeError):
            return match.group(0)
        if not lines:
            return match.group(0)
        match_seed = offset_seed + count
        selected = random.Random(match_seed).choice(lines)
        if not budget.take_chars(selected):
            return match.group(0)
        count += 1
        if "__" in selected or "{" in selected:
            return wildcards.process_wildcard_syntax(
                selected, match_seed, debug, recursion_depth + 1, _budget=budget
            )
        return selected

    return re.sub(r"__([^_\\/][^__]*?)__", replacement, prompt)


class _Case(unittest.TestCase):
    FILES: dict[str, str] = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "wildcards"
        self.folder.mkdir()
        for name, content in self.FILES.items():
            self.add(name, content)
        for patcher in (
            patch.object(wildcards, "PLUGIN_WILDCARD_DIR", str(self.root / "plugin")),
            patch.object(wildcards, "get_comfyui_base_path", lambda: str(self.root)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, name, content):
        path = self.folder / f"{name}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def expand(self, text, seed=0):
        return wildcards.process_wildcard_syntax(text, seed)


class UnderscoreNameTests(_Case):
    FILES = {
        "color": "red",
        "hair_color": "blue",
        "a/b_c": "nested name",
        "a_b/c": "nested folder",
        "one_two_three": "several",
        "tail_": "with tail",
        "tail": "without tail",
        "_lead": "with lead",
        "outer": "__hair_color__ inside",
        "choice_of": "__color__",
        "empty_x": "",
        "bad_x": b"\xff\xfe\xfa",
    }

    def test_names_with_underscores_expand_inline(self):
        for text, expected in (
            ("__hair_color__", "blue"),
            ("a __a/b_c__ b", "a nested name b"),
            ("__a_b/c__", "nested folder"),
            ("__one_two_three__", "several"),
            ("__a\\b_c__", "nested name"),
            ("__color__ and __hair_color__", "red and blue"),
            ("__hair_color____color__", "bluered"),
            ("__choice_of__", "red"),
        ):
            with self.subTest(text):
                self.assertEqual(expected, self.expand(text))

    def test_inside_a_file_and_inside_a_choice(self):
        self.assertEqual("blue inside", self.expand("__outer__"))
        self.assertEqual("blue", self.expand("{__hair_color__|__hair_color__}"))

    def test_from_the_dropdown_and_from_random(self):
        node = wildcards.WildcardsNode()
        prompts = {f"prompt_{slot}": "" for slot in range(1, 8)}

        self.assertEqual(("blue",), node.process(0, **prompts, wildcard_1="hair_color"))
        with patch.object(wildcards, "get_all_wildcards", lambda: ["hair_color"]):
            self.assertEqual(("blue",), node.process(0, **prompts, wildcard_1="Random"))

    def test_names_the_markers_cannot_hold(self):
        # A leading underscore, a trailing one and two in a row belong to the marker.
        self.assertEqual("___lead__", self.expand("___lead__").replace("with lead", "EXPANDED"))
        self.assertEqual("without tail_", self.expand("__tail___"))
        self.assertEqual("__a__b__", self.expand("__a__b__"))

    def test_a_missing_empty_or_unreadable_file_keeps_its_closing_marker(self):
        for name in ("foo_bar baz", "empty_x", "bad_x"):
            with self.subTest(name):
                self.assertEqual(f"__{name}red", self.expand(f"__{name}__color__"))

    def test_a_missing_name_can_hold_the_next_one_back(self):
        # Named limit: the text between them is read as a name of its own and takes the next opening marker.
        self.assertEqual("__no_file__, __hair_color__", self.expand("__no_file__, __hair_color__"))

    def test_names_that_leave_the_wildcard_folder_stay_literal(self):
        (self.root / "a_b.txt").write_text("outside", encoding="utf-8")

        for text in ("__../a_b__", f"__{self.root.as_posix()}/a_b__", "__x/../../a_b__"):
            with self.subTest(text[:20]):
                self.assertNotIn("outside", self.expand(text))

    def test_a_miss_does_not_move_the_seed(self):
        self.add("many_lines", "\n".join(f"line{number}" for number in range(50)))

        for seed in SEEDS:
            with self.subTest(seed=seed):
                self.assertEqual("__m_1" + self.expand("__many_lines__", seed), self.expand("__m_1__many_lines__", seed))


class LimitTests(_Case):
    FILES = {"color": "red", "hair_color": "blue", "loop_x": "{__loop_x__|__loop_x__}"}

    def limit(self, steps):
        patcher = patch.object(wildcards, "MAX_WILDCARD_EXPANSIONS", steps)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lookups(self):
        seen = []
        resolve = wildcards.resolve_wildcard_path

        def record(name):
            seen.append(name)
            return resolve(name)

        patcher = patch.object(wildcards, "resolve_wildcard_path", record)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def test_self_reference_stays_bounded(self):
        started = time.monotonic()

        output = self.expand("__loop_x__")

        self.assertLess(time.monotonic() - started, 30)
        self.assertLessEqual(len(output), 2 * wildcards.MAX_WILDCARD_EXPANSION_CHARS)
        self.assertEqual(output, self.expand("__loop_x__"))

    def test_misses_do_not_use_up_the_expansion_budget(self):
        self.limit(3)

        self.assertEqual("__m_1__m_2blue red red", self.expand("__m_1__m_2__hair_color__ __color__ __color__"))

    def test_after_the_miss_limit_nothing_is_looked_up(self):
        self.limit(3)
        seen = self.lookups()
        text = "__m_1__m_2__m_3__m_4__hair_color__"

        self.assertEqual(text, self.expand(text))
        self.assertEqual(["m_1", "m_2", "m_3"], seen)

    def test_refused_names_do_not_count(self):
        self.limit(1)

        self.assertEqual("__a_\nb__c_|dblue", self.expand("__a_\nb__c_|d__hair_color__"))

    def test_nothing_is_looked_up_once_the_budget_is_exhausted(self):
        self.limit(1)
        seen = self.lookups()

        self.assertEqual("red __color__ __hair_color__", self.expand("__color__ __color__ __hair_color__"))
        self.assertNotIn("hair_color", seen)

    def test_long_hostile_texts_end_quickly(self):
        for text in ("__a" + "_a" * 100_000, "__" * 100_000, "__" + "a_" * 30_000 + "__", "_" * 200_001):
            with self.subTest(text[:8] + "..."):
                started = time.monotonic()

                self.assertEqual(text, self.expand(text))

                self.assertLess(time.monotonic() - started, 10)


class UnchangedOutputTests(_Case):
    FILES = {
        "color": "red\nblue\ngreen",
        "a": "x\ny",
        "nest": "__color__ and __missing__ {__a__|b}\n__a__",
        "dir/name": "__a__ n",
    }
    PIECES = ("__", "_", "color", "a", "nest", "dir", "name", "missing", " ", "/", "\\", "\n", "{", "|", "}")

    def texts(self):
        generator = random.Random(5)
        yield from ("__color__ __nest__ __dir/name__", "___color___", "__\ncolor__", "{__a__|__color__} __nest__")
        for _ in range(1500):
            yield "".join(generator.choice(self.PIECES) for _ in range(generator.randint(1, 14)))

    def test_output_equals_the_previous_release_without_underscore_files(self):
        for steps in (wildcards.MAX_WILDCARD_EXPANSIONS, 3):
            with patch.object(wildcards, "MAX_WILDCARD_EXPANSIONS", steps):
                for number, text in enumerate(self.texts()):
                    seed = SEEDS[number % len(SEEDS)]
                    with patch.object(wildcards, "find_and_replace_wildcards", previous_find_and_replace):
                        expected = self.expand(text, seed)
                    self.assertEqual(expected, self.expand(text, seed), (steps, seed, text))


if __name__ == "__main__":
    unittest.main()
