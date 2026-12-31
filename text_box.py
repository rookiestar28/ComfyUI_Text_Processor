NODE_ID = "TP_TextBox"
DISPLAY_NAME = "Text Box Advanced"
UI_KEY = "tp_text_box"


class TextBox:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": True,
                        "widgetType": "TP_TEXT_BOX",
                        "tooltip": (
                            "Typed text. While it is empty, the box shows the connected text after a run. "
                            "Spaces and line breaks count as typed text."
                        ),
                    },
                ),
            },
            "optional": {
                "input_text": (
                    "STRING",
                    {
                        "forceInput": True,
                        "tooltip": (
                            "Text from another node. It is used when nothing is typed, or together with the typed text when concat is on. "
                            "Markdown shows formatted; the output keeps the source text."
                        ),
                    },
                ),
                "concat": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "Join the connected text and the typed text, connected text first. When off, typed text is used alone.",
                    },
                ),
                "separator": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "Text put between the two parts when concat is on, exactly as typed.",
                    },
                ),
                "separator_new_line": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "Add one line break after the separator, so the typed text starts on a new line when concat is on.",
                    },
                ),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("text",)
    OUTPUT_TOOLTIPS = ("Typed text, connected text, or both joined when concat is on.",)
    FUNCTION = "process"
    CATEGORY = "ComfyUI Text Processor"
    OUTPUT_NODE = True
    DESCRIPTION = "Shows typed or connected text in a large text box, formats connected Markdown, and can join both texts. It runs even when nothing uses its output."
    SEARCH_ALIASES = ["text box", "textbox", "show text", "display text", "preview text", "concat text", "multiline text", "markdown", "md viewer"]

    def process(self, text="", input_text=None, concat=False, separator="", separator_new_line=False):
        upstream = None if input_text is None else str(input_text)
        if not upstream:
            result = text
        elif not text:
            result = upstream
        elif concat:
            result = f"{upstream}{separator}{chr(10) if separator_new_line else ''}{text}"
        else:
            result = text
        # Only the connected text goes to the page. The joined text must not: the page could store it as typed text.
        return {"ui": {UI_KEY: [{"upstream": upstream}]}, "result": (result,)}


NODE_CLASS_MAPPINGS = {NODE_ID: TextBox}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}
