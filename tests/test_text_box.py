import ast
import importlib
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = json.loads((ROOT / "tests" / "fixtures" / "node_contracts_v1.json").read_text(encoding="utf-8"))
UP = "上游 <b>one</b>\r\n  line 2 "
TYPED = " typed\ntext\\n "


def _module():
    return importlib.import_module("text_box")


def _run(**values):
    returned = _module().TextBox().process(**values)
    return returned["result"][0], returned["ui"]


class TextBoxResultTests(unittest.TestCase):
    def test_every_combination_of_typed_and_connected_text(self):
        both = {"text": TYPED, "input_text": UP}
        for label, values, expected in (
            ("nothing", {}, ""),
            ("typed only", {"text": TYPED}, TYPED),
            ("typed only, concat", {"text": TYPED, "concat": True, "separator": "|", "separator_new_line": True}, TYPED),
            ("connected only", {"input_text": UP}, UP),
            ("connected only, concat", {"input_text": UP, "concat": True, "separator": "|", "separator_new_line": True}, UP),
            ("connected and empty", {"text": TYPED, "input_text": ""}, TYPED),
            ("connected and empty, concat", {"text": TYPED, "input_text": "", "concat": True, "separator": "|"}, TYPED),
            ("both empty, concat", {"text": "", "input_text": "", "concat": True, "separator": "|"}, ""),
            ("both", both, TYPED),
            ("both, separator without concat", {**both, "separator": "|", "separator_new_line": True}, TYPED),
            ("both, concat", {**both, "concat": True}, UP + TYPED),
            ("both, separator", {**both, "concat": True, "separator": ", "}, UP + ", " + TYPED),
            ("both, line break", {**both, "concat": True, "separator_new_line": True}, UP + "\n" + TYPED),
            ("both, separator and line break", {**both, "concat": True, "separator": ", ", "separator_new_line": True}, UP + ", \n" + TYPED),
            ("separator as typed", {**both, "concat": True, "separator": r"\n"}, UP + r"\n" + TYPED),
            ("a space is typed text", {"text": " ", "input_text": UP}, " "),
        ):
            with self.subTest(label):
                self.assertEqual(expected, _run(**values)[0])

    def test_only_the_connected_text_is_sent_to_the_page(self):
        for label, values, upstream in (
            ("no connection", {"text": TYPED}, None),
            ("muted upstream", {"text": TYPED, "input_text": None}, None),
            ("connected and empty", {"input_text": ""}, ""),
            ("concat", {"text": TYPED, "input_text": UP, "concat": True}, UP),
        ):
            with self.subTest(label):
                self.assertEqual({"tp_text_box": [{"upstream": upstream}]}, _run(**values)[1])

    def test_values_that_are_not_strings_become_text(self):
        for value, expected in ((7, "7"), (0, "0"), (False, "False"), (["a"], "['a']")):
            with self.subTest(value=value):
                self.assertEqual((expected, {"tp_text_box": [{"upstream": expected}]}), _run(input_text=value))


class TextBoxContractTests(unittest.TestCase):
    def test_inputs_follow_the_contract(self):
        node = _module().TextBox
        inputs = node.INPUT_TYPES()
        self.assertEqual(["required", "optional"], list(inputs))
        self.assertEqual(["text"], list(inputs["required"]))
        self.assertEqual(["input_text", "concat", "separator", "separator_new_line"], list(inputs["optional"]))
        kind, options = inputs["required"]["text"]
        self.assertEqual(("STRING", "", True, "TP_TEXT_BOX"), (kind, options["default"], options["multiline"], options["widgetType"]))
        self.assertIs(True, inputs["optional"]["input_text"][1]["forceInput"])
        self.assertNotIn("default", inputs["optional"]["input_text"][1])
        self.assertEqual(
            {"concat": ("BOOLEAN", False), "separator": ("STRING", ""), "separator_new_line": ("BOOLEAN", False)},
            {name: (spec[0], spec[1]["default"]) for name, spec in inputs["optional"].items() if name != "input_text"},
        )
        fixture = CONTRACTS["nodes"]["TP_TextBox"]
        self.assertEqual(
            {group: [entry["name"] for entry in fixture[group]] for group in ("required", "optional")},
            {group: list(entries) for group, entries in inputs.items()},
        )
        for entries in inputs.values():
            for name, spec in entries.items():
                with self.subTest(name):
                    self.assertTrue(spec[1]["tooltip"].strip())

    def test_public_identity(self):
        module = _module()
        node = module.TextBox
        self.assertEqual({"TP_TextBox": node}, module.NODE_CLASS_MAPPINGS)
        self.assertEqual({"TP_TextBox": "Text Box Advanced"}, module.NODE_DISPLAY_NAME_MAPPINGS)
        self.assertEqual((("STRING",), ("text",)), (node.RETURN_TYPES, node.RETURN_NAMES))
        self.assertEqual(1, len(node.OUTPUT_TOOLTIPS))
        self.assertEqual("ComfyUI Text Processor", node.CATEGORY)
        # Without this a box at the end of a branch would never run and never show its connected text.
        self.assertIs(True, node.OUTPUT_NODE)
        self.assertFalse(hasattr(node, "IS_CHANGED"))

    def test_module_imports_nothing(self):
        tree = ast.parse((ROOT / "text_box.py").read_text(encoding="utf-8"))
        self.assertEqual([], [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))])


if __name__ == "__main__":
    unittest.main()
