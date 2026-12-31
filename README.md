# ComfyUI Text Processor

An advanced automation toolkit with 24 production nodes for text processing, reusable storage, dynamic prompts, seed orchestration, image and mask workflows, composition, and export.

![Workflow Demo](./examples/advanced_text_filter.png)

---

<details><summary><h2>Latest Updates - Click to expand</h2></summary>

<details>

<summary><strong>Text Box Advanced shows Markdown</strong></summary>

- `TextBox` is now called `Text Box Advanced`. Saved workflows keep working.
- Connected text in Markdown shows formatted by itself: headings, lists, tables, code, links, and more.
- The output stays the source text, and typing works as before.

</details>

<details>

<summary><strong>New TextBox node with large green text</strong></summary>

- `TextBox` shows typed or connected text in large, bright green letters on black and gives it out as one string.
- Text from another node shows after a run while nothing is typed; typed text comes first.
- Turn `concat` on to join the connected text and the typed text, with an optional separator and line break.
- Host tooltips now cover all 189 visible inputs across 24 nodes.

</details>

<details>

<summary><strong>Advanced Text Filter can insert text</strong></summary>

- New operations `insert between`, `insert before start text`, and `insert after start text`
  add the text of the new `insert_text` field at the first match and keep all other text.
- The new `insert_on_new_line` switch starts the added text on a new line.
- Saved workflows and API prompts keep working, and every value stays in its field.

</details>

<details>

<summary><strong>Base64 to Image also encodes images</strong></summary>

- `Base64 to Image` has new optional inputs and four new outputs: an image connected to `encode_image` is given out as
  base64 text, as a data URI, and with its MIME type, in PNG, JPEG, or WEBP.
- Decoding is unchanged, and saved workflows give the same results.

</details>

<details>

<summary><strong>Advanced Image Loader loads from a folder</strong></summary>

- `Advanced Image Loader` has a new `folder` mode: every queued prompt loads the next image of a folder, either in
  random order without repeats or by file name.
- A new `filename` output gives the name of the loaded file.
- The folder must be one of the [allowed image folders](#allowed-image-folders).

</details>

<details>

<summary><strong>Wildcard names with underscores now expand</strong></summary>

- Fixed: a wildcard file whose name or folder contains an underscore, such as
  `__hair_color__`, was listed but stayed as written.
- **Changed results:** a saved prompt that names such a file now expands it, and
  later random picks in the same text can then differ for the same seed.

</details>

<details>

<summary><strong>Load Image Batch advances on every prompt and accepts linked inputs</strong></summary>

- Fixed: in `incremental_image` mode, queuing the same prompt again returned the
  cached image instead of the next one.
- Fixed: a `path`, `pattern`, or `index` connected from another node stopped the
  prompt before it started.

</details>

<details>

<summary><strong>Text Storage no longer loses entries</strong></summary>

- Fixed: with a damaged or empty `text_storage.json`, the next save replaced all
  older entries with the new one. The damaged file is now kept under a new name.
- Saving replaces a file only after the new content is complete.

</details>

<details>

<summary><strong>Load Image Batch and Load Mask read only from allowed folders</strong></summary>

- **Changed behavior:** `Load Image Batch` and `Load Mask` now read only inside the
  ComfyUI input, output, and temp folders, and inside folders that you name in
  `image_folders.txt` in this node pack's folder.
- A workflow that reads another folder stops with an error until that folder is
  listed. See [Allowed image folders](#allowed-image-folders) for the setup and
  for every case that changes.
- To start your list, copy `image_folders.example.txt`. Changes to the list take
  effect at the next run, without a restart.
- **Changed in 1.12.0:** the list file is the only way to add folders. Version 1.11.0
  also read the `TEXT_PROCESSOR_IMAGE_FOLDERS` environment variable; it is now
  ignored, so copy its folders into the list.

</details>

<details>

<summary><strong>Publishing tools checked before every release</strong></summary>

- Every pull request and push now checks that the publishing tools can be installed,
  so a version conflict shows up before a release instead of during it.
- Updated the publishing tools, including a security fix in one of their
  dependencies. The node pack itself still needs no additional packages.

</details>

<details>

<summary><strong>Advanced Image Loader added</strong></summary>

- Added `Advanced Image Loader`, which loads one image from an uploaded file or
  from base64 text, with the same formats, limits, and mask rules as
  `Base64 to Image`.
- Files are read only inside the ComfyUI input, output, and temp folders, and a
  file replaced under the same name reloads on the next run.
- A missing or invalid image never stops the workflow: the node prints one terminal
  warning and outputs no image, or a black placeholder if you choose it.
- Host tooltips now cover all 175 visible inputs across 23 nodes.

</details>

<details>

<summary><strong>More image and mask nodes accept an empty input</strong></summary>

- `Advanced Image Saver`, `Image Cropper`, `Image Concat Advanced`,
  `Add Text to Image`, and `Save Mask` now skip an empty upstream image or mask by
  default, print one terminal warning, and let the workflow continue.
- The new `on_empty_image` option (`on_empty_mask` in `Save Mask`) can restore the
  previous behavior: `error`, or `placeholder` in `Add Text to Image`, which
  previously output a black image.
- Saved workflows and API prompts load without changes.

</details>

<details>

<summary><strong>Advanced Image Saver always saves in the output folder</strong></summary>

- **Changed behavior:** `Advanced Image Saver` no longer writes to absolute paths
  outside the ComfyUI output folder. A workflow that used one now saves to the
  output folder itself, and the terminal says so.
- To save to another folder or drive, start ComfyUI with `--output-directory`.
- The former `allow_absolute_output_path` option is retired and ignored; saved
  workflows keep their other values.

</details>

<details>

<summary><strong>Simple Expression supports conditional expressions</strong></summary>

- The `Simple Expression (Integers / Floats / Strings)` nodes accept
  `x if condition else y` again, for example `a if a > b else b`. Before this
  change such expressions returned the `Error` fallback.
- Only the selected branch is evaluated, so a guard such as
  `b // a if a != 0 else 0` returns `0` when `a` is `0` instead of failing.
- Every part of the expression is still checked against the same allowlist and
  limits; node inputs and outputs are unchanged.

</details>

<details>

<summary><strong>MiniMax H3 Resolution Selector added</strong></summary>

- Added `MiniMax H3 Resolution Selector`, which turns a Core `Resolution Selector`
  aspect preset into the MiniMax H3 video canvas (768-pixel short edge, at most
  1008 tokens per frame) and a first-stage size for two-pass latent upscaling.
- The first stage always reaches the final size with the same factor on both axes,
  so the latent upscale does not distort the picture. Choose it by
  `scale by multiplier`, `target dimensions` or `megapixels`, or use `single pass`;
  `factor_policy` can limit the choice to the factors a 3D latent upscaler was
  trained on.
- Outputs include the upscale factor, the first-stage scale for low-resolution
  scale inputs, tokens per frame and a one-line summary. An experimental
  `token_cap` canvas uses the largest same-aspect size within the token limit.
- Host tooltips now cover all 166 visible inputs across 22 nodes.

</details>

<details>

<summary><strong>Resize Image Advanced accepts an empty image</strong></summary>

- `Resize Image Advanced` has a new `on_empty_image` option. With the default
  `skip`, an empty upstream image, such as `Base64 to Image` output after a failed
  decode, no longer stops the workflow: the node prints one terminal warning and
  outputs no image, no mask, and a 0 x 0 size. `error` keeps the previous error.
- A malformed image is still reported as an error, and saved workflows and API
  prompts keep working without changes.
- Host tooltips now cover all 158 visible inputs across 21 nodes.

</details>

<details>

<summary><strong>Base64 image decoding added</strong></summary>

- Added `Base64 to Image`, which decodes base64 or `data:image/...;base64,` text
  into image and mask outputs with strict input checks, size and pixel limits,
  EXIF orientation, alpha masks, and 16-bit image support.
- Empty or invalid input never stops the workflow: the node prints one terminal
  warning and, by default, outputs no image, so optional image inputs such as
  MiniMax H3 reference images behave as if nothing were connected. The
  `on_failure` option can output a black placeholder image instead.
- Host tooltips now cover all 157 visible inputs across 21 nodes.
- Fixed Registry publishing by restoring a publishing-tool dependency version
  compatible with comfy-cli, and updated a CI dependency.

</details>

<details>

<summary><strong>Workflow tabs, wildcard safety, and community fixes</strong></summary>

- `Global Random Seed` readback now updates widgets only in the workflow tab that
  queued the prompt, so switching tabs before it arrives no longer overwrites
  another workflow's seeds.
- `Wildcards Processor` no longer hangs on wildcard files that refer back to
  themselves; each expansion is capped, leftover tokens stay as written, and
  ordinary prompts expand exactly as before.
- Included community fixes: safer `Advanced Image Saver` filename delimiters and
  output-path checks, `Text Storage` reads kept inside the storage folders with a
  lock that no longer spins, and `Image Cropper` / mask handling for single images,
  tiny crops, empty batches, and 2D or bfloat16 masks.
- Refreshed compatibility contracts for ComfyUI Core 0.47 and Frontend 1.61,
  including the separate graph that Frontend 1.61 keeps for each open workflow.
- Updated CI and publishing tool dependencies.

</details>

<details>

<summary><strong>Seed readback and host compatibility updated</strong></summary>

- Fixed `Global Random Seed` widget readback inside open and closed nested
  subgraphs, keeping repeated local node IDs separate.
- Added safe handling for missing or ambiguous graph paths without changing
  backend seed assignments or numeric precision safeguards.
- Expanded compatibility regressions for newer Core and Frontend source snapshots,
  including widget restoration, output feedback, help, and package boundaries.
- Updated vulnerable CI tooling dependencies without adding node runtime packages.

</details>

<details>

<summary><strong>Resolution selection modes and output feedback improved</strong></summary>

- Added `Advanced Resolution Selector` presets, custom ratios, portrait and
  landscape direction selection, and four reproducible fixed or seeded-random
  modes.
- Added `randomize_ratio` to keep the selected direction while choosing one of six
  seeded ratio presets; `1:1`, `custom`, and legacy `21:9` are excluded from this
  mode's output pool.
- Removed `21:9` from new-workflow menus and random preset sampling while preserving
  compatible execution for existing `fixed` and `randomize` workflows that store it.
- Added multiple-aligned megapixel diagnostics and runtime `width: N` /
  `height: N` labels beside the output connections after successful execution.

</details>

<details>

<summary><strong>Workflow and image tools expanded</strong></summary>

- Added `Global Random Seed`, a zero-wire uint32/uint53 controller with bounded
  queue actions, distribution modes, precision-safe browser readback, and legacy
  uint64 workflow compatibility.
- Added `Resize Image Advanced` and `Load Image Batch` for advanced
  resize/mask alignment and validated single, incremental, or seeded-random image
  loading.
- Expanded `Image Concat Advanced` with directional wrapped grids, and made
  `Save Mask` return the original mask for downstream chaining.

</details>

<details>

<summary><strong>Image output and text rendering hardened</strong></summary>

- Advanced Image Saver now constrains output paths, avoids unsafe external
  previews, supports privacy-controlled metadata, and exposes aesthetic scores.
- Aesthetic Predictor loading is explicit and safer, with remote-code opt-in,
  device/precision fallback, clearer diagnostics, and optional model caching.
- Add Text to Image now handles empty/list inputs safely and supports adaptive
  English/CJK wrapping, font resizing, height limits, and ellipsis truncation.

</details>

<details>

<summary><strong>Text processing, expressions, and storage improved</strong></summary>

- Added `Split String` to split text once at the first literal delimiter and return
  separate `left` and `right` outputs.
- Advanced Text Filter now normalizes missing-match routing and preserves
  correct before/after marker ownership across literal and regex boundaries.
- Hardened LLM parsing with first-valid bounded JSON extraction, complete
  punctuation-aware code-fence info strings, identifier-safe Markdown cleanup, and
  input-safe static diagnostics.
- Simple Expression now uses a bounded built-in interpreter for allowlisted math,
  comparison, boolean, and string operations without dynamic Python execution.
- Text Scraper remains available for workflow compatibility but remote fetching is
  disabled; Wildcards uses safer source resolution and path handling.
- Text Storage prefers the ComfyUI user directory while retaining legacy reads,
  delete compatibility, and a clear empty-state placeholder.

</details>

<details>

<summary><strong>Host compatibility, guidance, and packaging refreshed</strong></summary>

- Version 1.8.5 supports Python 3.10+ and ComfyUI Core 0.22.3+, with contracts
  covering the Desktop floor and newer source observations.
- Production nodes remain on the compatible V1 API while V3 migration stays
  deferred until a newer stable ComfyUI node API is available.
- All 155 visible inputs now include tooltips, 10 complex nodes provide Markdown
  help, and backend plus real-browser regression coverage protects host behavior.
- Registry package validation now checks the exact public file set and source bytes,
  keeps development-only files out, and blocks known unsafe execution or network
  capability patterns before publication.

</details>

</details>

## Table of Contents

- [Installation](#installation)
- [Compatibility and host support](#compatibility-and-host-support)
- [Advanced Text Filter Node](#1-advanced-text-filter-node-core)
- [Text Utilities](#2-text-utilities)
- [Logic & Math Nodes](#3-logic--math-nodes)
- [Image Utilities](#4-image-utilities)
- [License](#license)

---

## Installation

### Method 1: Via ComfyUI Manager (Recommended)

This is the easiest way to install the node pack.

1. Open **ComfyUI Manager** within your ComfyUI interface.
2. Click on **"Custom Nodes Manager"**.
3. Search for `ComfyUI Text Processor`.
4. Click **Install** and wait for the process to complete.
5. **Restart ComfyUI**.

### Method 2: Manual Installation

If you prefer terminal commands or don't use the Manager:

1. Navigate to your custom nodes directory:

    ```bash
    cd ComfyUI/custom_nodes/
    ```

2. Clone this repository:

    ```bash
    git clone https://github.com/rookiestar28/ComfyUI_Text_Processor.git
    ```

3. Standard nodes require no additional third-party runtime packages. For optional
   built-in aesthetic scoring support, install:

    ```bash
    pip install aesthetic-predictor-v2-5
    ```

4. **Restart ComfyUI**.

---

### Asset Setup (Optional)

* **Fonts:** Place your `.ttf` or `.otf` files in `ComfyUI/custom_nodes/ComfyUI_Text_Processor/fonts/` for the *Add Text to Image* node.
* **Wildcards:** Place your wildcard text files in `ComfyUI/wildcards/` or `ComfyUI/custom_nodes/ComfyUI_Text_Processor/wildcards/`.
* **Image folders:** To let the image loaders read folders outside ComfyUI's input, output, and temp folders, copy `image_folders.example.txt` to `image_folders.txt` in `ComfyUI/custom_nodes/ComfyUI_Text_Processor/` and list one folder per line. See [Allowed image folders](#allowed-image-folders).

---

## Compatibility and host support

* **Release requirements:** ComfyUI Text Processor 1.13.0 requires Python 3.10+ and ComfyUI Core 0.22.3+.
* **Validated Desktop floor:** Desktop 0.9.4 with Core 0.22.3 and Frontend 1.43.18 is the oldest host combination covered by the compatibility contract.
* **Compatibility evidence:** Core 0.29.0 / Frontend 1.49.1 is a historical contract snapshot. Offline source-derived regressions now distinguish the Desktop floor, Core 0.47.0 with its declared Frontend 1.60.3, and independent Frontend 1.61.11 sources observed on 2026-12-03, including the separate graph that Frontend 1.61 keeps for each open workflow. The 2026-10-29 observations (Core 0.43.0, Frontends 1.57.6 and 1.60.0) remain as historical fixtures. The Core and independent Frontend checkouts include commits after their version tags. These tests exercise local facades and the node pack; they do not certify execution on those host builds or change the minimum supported version.
* **Node API posture:** Production nodes remain on V1 for compatibility. V3 migration is intentionally deferred until ComfyUI publishes a stable node API newer than the experimental `v0_0_2` contract.
* **In-app guidance:** All 189 visible node inputs provide host tooltips, and 10 complex nodes also provide fallback Markdown help in ComfyUI's node-help surface.

---

## 1. Advanced Text Filter Node (Core)

This is a powerful and flexible text processing node for ComfyUI, designed to automate and simplify your dynamic prompt workflows.

Whether you need to precisely extract sections from a large text block, insert text at a marker, batch replace keywords, or clean up messy text, this node provides robust support. Its **dual-output design** allows you to create complex **node chaining**, passing the remaining text from one node to the next for further processing.

### Core Features

* **Dual Outputs (Node Chaining)**: Provides `processed_text (Target)` and `remaining_text` outputs. You can chain the `remaining_text` to another `AdvancedTextFilter` node for multi-step text parsing.
* **20 Operation Modes**:
  * Global Find/Replace/Extract
  * First-Match Split/Between
  * First-Match Insert
  * Format Cleanup
  * LLM Output Parsing (JSON, Code blocks)
* **Robust Error Handling:** If no match is found, `return original text` routes preprocessed input to `processed_text (Target)` and clears `remaining_text`; `return empty string` reverses those outputs; `trigger error` raises a static node error.
* **Powerful Regex Support**: A `use_regex` toggle switches all find and split operations to use Regular Expressions. **Now supports `DOTALL` mode** for multi-line matching.
  * Regex extract with one capture group returns the captured text; multiple capture groups are joined as `group1 | group2`.
* **Multi-Keyword Handling**: `Find/Replace` operations support multiple, comma-separated (`,`) targets in the `optional_text_input` field.
* **Input Flexibility**: An optional `external_text` input allows you to concatenate two text sources (like B-box data and a prompt) before processing.
* **Pre-processing**: Built-in `to UPPERCASE` / `to lowercase` functions to normalize case before any operation.

### Operation modes

The node's operations are split into six categories:

#### A. Find / Replace / Extract (Global Operations)

This group finds and processes **all** matching instances. It uses the `optional_text_input` field as the target.

* **`find and remove`**: Removes all specified keywords.
* **`find and replace`**: Replaces all keywords with `replace_with_text`.
* **`find all (extract)`**: Extracts all matched keywords; returns original text with matches removed as "remaining".

#### B. Split & Between (First Match Only)

This group targets only the **first** matched instance. It uses the `start_text` and `end_text` fields.

* **`extract between`** / **`remove between`**
* **`extract before start text`** / **`remove before start text`**
* **`extract after start text`** / **`remove after start text`**

#### C. Insert (First Match Only)

This group adds the text of the `insert_text` field at the first match and keeps all other text. The field is directly below `replace_with_text` and may hold several lines. The examples use the text `A[old]B` with `start_text` `[`, `end_text` `]`, and `insert_text` `X`:

| Operation | Where the text goes | Fields used | Result |
| --- | --- | --- | --- |
| **`insert between`** | Directly before `end_text`, after any text already between the markers | `start_text`, `end_text`, `insert_text` | `A[oldX]B` |
| **`insert before start text`** | Directly before `start_text` | `start_text`, `insert_text` | `AX[old]B` |
| **`insert after start text`** | Directly after `start_text` | `start_text`, `insert_text` | `A[Xold]B` |

* The full text comes out of `processed_text (Target)`; `remaining_text` is empty.
* `insert_text` is added exactly as typed. `use_regex` applies only to the markers, and `case_conversion` does not change the added text.
* **`insert_on_new_line`** (off by default) is the switch below `insert_text`. When on, it always adds one line break before the added text, so `A[old]B` with `insert between` gives `A[old`, then `X]B` on the next line. It also works when `insert_text` is connected to another node. It does not check for a line break that is already there.
* When a marker is missing, nothing is inserted and `if_not_found` decides the result. An empty `insert_text` leaves the text unchanged, also with `insert_on_new_line` on.
* To add a tag to a prompt section such as `quality: masterpiece;`, use `insert between` with `start_text` `quality:`, `end_text` `;`, and `insert_text` `, best quality`. The result is `quality: masterpiece, best quality;`.

#### D. Text Cleanup

* `remove empty lines`, `remove newlines`, `strip lines (trim)`, `remove all whitespace`.

#### E. LLM Utilities

Specialized tools for processing raw outputs from Large Language Models (LLMs).

* **`LLM: extract code block (```)`**: Extracts code content strictly within triple backticks.
* **`LLM: extract JSON object ({...})`**: Locates and extracts the first valid JSON object structure, useful for chaining with JSON parsers.
* **`LLM: clean markdown formatting`**: Removes bold (`**`), italics (`*`), headers (`#`), and links to return clean, plain text.

#### F. Batch Operations

Designed for Img2Text workflows or bulk cleaning.

* **`batch replace (use replacement_rules)`**: Performs multiple find-and-replace operations in a single pass.
  * Uses the `replacement_rules` input box at the bottom of the node. No other operation uses this box.
  * **Syntax:** `find_text -> replace_text` (one rule per line).
  * Example:

      ```text
      ugly -> beautiful
      bad hands -> detailed hands
      error_tag -> 
      ```

  * Supports Regex if `use_regex` is enabled.

### Advanced Text Filter behavior contract

* **Missing-match policy:** For every search, extraction, boundary, and LLM parsing operation, "return original text" sends the preprocessed input to processed_text and an empty string to remaining_text; "return empty string" reverses those outputs; "trigger error" raises a node error with a static reason.
* **Preprocessing order:** external_text concatenation and case conversion happen before matching, so fallback output uses the fully preprocessed input.
* **First-match markers:** With LEFT<MARK>RIGHT, extracting before returns LEFT / <MARK>RIGHT, removing before returns <MARK>RIGHT / LEFT, extracting after returns RIGHT / LEFT<MARK>, and removing after returns LEFT<MARK> / RIGHT.
* **Insertion:** insert_text is added as typed at the first match, after one line break when insert_on_new_line is on, remaining_text is empty, and neither use_regex nor case_conversion changes the added text. When a marker is missing, nothing is inserted and the missing-match policy applies.
* **JSON extraction:** The node returns the first valid JSON object, skips malformed candidates, rejects arrays, scalars, and non-standard numeric constants, and inspects at most 1,024 candidate opening braces.
* **Code fences:** Code extraction removes complete opening info strings, including punctuation-bearing language names; unlabeled, CRLF, inline, multiple, and unmatched fences follow the same two-output contract.
* **Markdown cleanup:** Supported formatting delimiters are removed while literal underscores inside identifiers such as snake_case are preserved.

---

## 2. Text Utilities

### Text Input Node

A smart text combiner that merges up to 7 text sources into a single string.

* **Flexible Inputs:** Mix of 3 input slots (for chaining) and 4 text widgets (for manual input).
* **Auto-Cleaning:** Automatically filters out empty inputs to prevent double separators.
* **Fun Fallback:** If no input is provided, it returns a cute placeholder prompt.

### Text Box Advanced

One large text box that shows typed text or text from another node, and shows connected Markdown formatted. It was
called TextBox in 1.13.0. The letters are bright green on black in every theme, and 6 px larger than the text size set
in ComfyUI: 16 px by default.

| `input_text` | Typed text | The box shows | Output, `concat` off | Output, `concat` on |
| --- | --- | --- | --- | --- |
| not connected | any | typed text | typed text | typed text |
| connected | yes | typed text | typed text | connected text + separator + typed text |
| connected | none | connected text, after a run | connected text | connected text |

* **Typing over connected text:** Start typing or paste, and the connected text makes room. Erase your text and it comes back. It can also be selected and copied.
* **Markdown:** Connected text that is clearly Markdown shows formatted while nothing is typed. The output is always the source text. Click the box, then press Ctrl+A and Ctrl+C to copy the source.
* **What counts as Markdown:** A heading, bold text, a closed code block, a table, a web link, a task, or at least two list or quote lines. Prompt syntax such as `__wildcard__`, `<lora:name:1>`, `(text:1.2)`, and `#tag` does not count. Typed text and text over 100,000 characters show as they are.
* **Nothing is loaded:** Pictures in Markdown show as links, so the box never contacts another site by itself.
* **Joining:** `separator` is used exactly as typed. `separator_new_line` adds one line break after it. When one of the two parts is empty, neither is added.
* **Spaces count:** A single space or line break in the box is typed text and hides the connected text.
* **Shown after a run:** ComfyUI knows the connected text only after a run. It is not saved in the workflow, so run once more after reloading the page.
* **Runs by itself:** Like a preview node, it runs with everything before it, even when nothing uses its output.
* **In a subgraph:** The text box works inside a subgraph but cannot be promoted to the subgraph node, because it has no input socket of its own. Connect `input_text` instead.

### Split String

Splits text once at the first literal, case-sensitive delimiter and returns two named
string outputs: `left` contains the text before the match, while `right` preserves
everything after it, including later delimiters. If the delimiter is absent, the node
returns the original text through `left` and an empty `right`. An empty delimiter is
invalid and raises `delimiter must not be empty`.

### Text Scraper Node

Retained as a compatibility placeholder so existing workflows continue to load. Remote
fetching is disabled, and the node returns a static explanatory message without making
network requests.

* **Workflow Compatible:** Preserves the existing URL and seed inputs plus the original
  string output so saved workflows remain loadable.
* **No Remote Access:** Ignores URL and seed values, performs no fetch, and returns one
  static disabled message.
* **Privacy Preserving:** Does not echo the supplied URL or write it to console output.

### Text Storage Nodes (Reader & Writer)

A persistent "clipboard" for ComfyUI. These nodes allow you to save and retrieve text data across different workflows or sessions. Current ComfyUI installs store new entries under the ComfyUI user directory when available, while legacy entries in this node's `text_storage/` folder remain readable.

#### **Text Storage (Writer)**

Saves text content to a file or internal database.

* **Inputs:**
  * `text_input`: The text content to save.
  * `filename_prefix`: Optional prefix for categorization (e.g., `ProjectA_`).
  * `save_name`: The main filename or key. Supports **Time Formatting** (e.g., `%Y-%m-%d`) and **Wildcards** (e.g., `***` for auto-incrementing 001, 002...).
  * `mode`:
    * **Add New (Auto Rename)**: Automatically avoids conflicts by renaming (e.g., `Log_2024-11-26_001.txt`).
    * **Overwrite Existing**: Replaces content if the name exists.
    * **Delete**: Removes the specified file/key from both the current user-directory storage and legacy plugin-local storage when both exist.
  * **`storage_format`**:
    * `json`: Saves as a key inside the internal `text_storage.json` database.
    * `txt`: Saves as a standalone `.txt` file for easy external editing.
* **Your entries are kept safe:**
  * A file is replaced only after the new content has been written completely, so a full disk, a crash, or text that cannot be saved leaves the old file as it was.
  * If `text_storage.json` is damaged or empty, the next JSON save renames it to `text_storage.json.damaged-<date>-<time>`, prints a terminal warning, and starts a new file. Nothing is repaired automatically; your old entries are still in the renamed file.
  * If `text_storage.json` cannot be read, for example because another program has locked it, a JSON save writes nothing and prints a terminal warning.
  * A read-only file is not replaced. Custom Windows access lists and hard links on a storage file are not carried over when it is replaced.

#### **Text Storage (Reader)**

Retrieves saved text content.

* **Unified List:** Automatically scans and lists both JSON keys and `.txt` files from the storage folder.
* **Contained Reads:** A `.txt` entry is read only when its name has no path separators and resolves inside a storage folder.
* **Passthrough:** Outputs the selected text content string.
* **> Important Note:** The dropdown list is generated when the node loads. If you have just saved a NEW file using the Writer node, you must **Refresh the ComfyUI Page (F5)** to see the new file appear in the Reader's list.

#### Text Storage vs Core SaveText

Newer ComfyUI Core releases include `SaveText`, a straightforward exporter that writes numbered `.txt`, `.md`, or `.json` files to the ComfyUI output directory and passes the submitted text through. Text Storage is the better fit when workflows need named persistent entries shared across sessions, a separate Reader, JSON/TXT storage, add-with-auto-rename, overwrite, delete, and legacy-entry fallback. `SaveText` was added after the validated Desktop floor, so it may not be available on older supported hosts.

### Wildcards Processor (Dynamic Prompt Mixer)

Generate rich, dynamic prompts using wildcard syntax (e.g., `__style__`) and random choices (e.g., `{cat|dog}`) through a flexible **7-slot mixer**.

* **Unified & Powerful (7-Slot Mixer)**:
    Replaces the previous Basic/Advanced split with a single, robust node. It features **7 input slots**, allowing you to combine manual text and wildcard files in complex layers.
* **Hybrid Inputs**:
    Each of the 7 slots offers both a **Text Box** (for manual prompt or `{choice}` syntax) and a **Dropdown Menu** (to select a wildcard file). They work together—you can use one, the other, or both simultaneously.
* **Smart "Random" Mode**:
    The dropdown menu includes a special **"Random"** option. When selected, it picks a random wildcard file from your collection for that specific slot, adding an extra layer of surprise.
* **Recursive Generation**:
    Fully supports nested wildcards (e.g., a wildcard file containing other `__wildcards__`), up to 10 nested levels.
* **Names with Underscores**:
    File and folder names may contain single underscores, such as `__hair_color__`. `__` marks where a name starts and ends, so a name that starts or ends with an underscore, or has two in a row, cannot be used. When a name with an underscore has no file, it stays as written; a second name after it in the same text can then stay as written too.
* **Bounded Expansion**:
    Wildcard files that refer back to themselves cannot hang a run. Each expansion is limited to 1,000 wildcard lookups or choices and 65,536 inserted characters; anything beyond that stays as written, and the same seed always gives the same result.
* **Independent Seeds**:
    Each input slot uses a unique internal seed offset. This ensures that even if you use the same `{A|B}` syntax in multiple slots, they won't rigidly output the same result.
* **Cross-Platform**:
    Fully supports nested subdirectories and handles Windows/Linux/macOS file paths correctly.
* **Wildcard Sources**:
    Looks in `ComfyUI/wildcards/` first, then this plugin's `wildcards/`; duplicate names are resolved from the ComfyUI root folder first.

---

## 3. Logic & Math Nodes

Control workflow seeds or safely process allowlisted expressions for dynamic
calculations and logic flow. Expression processing uses the package's bounded,
repository-owned AST interpreter and never invokes Python's dynamic execution built-ins.

### Simple Expression (Integers / Floats / Strings)

Perform mathematical calculations or string manipulations without writing complex code.

* **3 Variants:** Dedicated nodes for `Integers`, `Floats`, and `Strings`.
* **Variables:** Supports inputs `a`, `b`, and `c`. You can use them in your expression (e.g., `(a + b) * 2` or `a + " " + b`).
* **Allowlisted operations:** Numeric variants support arithmetic, comparisons, boolean logic, conditional expressions, and `int`, `float`, or `str` conversion. The string variant supports concatenation, repetition, comparisons, boolean logic, conditional expressions, `len`, and `str`.
* **Conditional expressions:** `x if condition else y` works in all three variants (for example `a if a > b else b`). Only the selected branch is evaluated, so `b // a if a != 0 else 0` returns `0` instead of failing when `a` is `0`.
* **Safe execution:** Exactly one bounded expression is interpreted by the package's own AST allowlist. Imports, attributes, subscripts, comprehensions, arbitrary calls, and dynamic Python execution are rejected.
* **Console Logging:** Optional toggle to print results to the console for debugging.

### Global Random Seed

`Global Random Seed`, under `ComfyUI Text Processor/Logic`, is a zero-wire
workflow controller: when it is present in a submitted prompt, the backend
assigns bounded seeds to recognized literal seed inputs without requiring
connections from `applied_seed`. The output remains available when another node
needs the applied base seed explicitly.

#### Width and compatibility

| `seed_width` | Inclusive range | Guidance |
| --- | ---: | --- |
| `uint32` (default) | `0..4294967295` | Use for workflows that include uint32-limited samplers or API nodes. |
| `uint53` | `0..9007199254740991` | Largest range that remains exact in standard JavaScript numeric widgets. |

The width is selected by the user; the controller does not execute or infer
arbitrary third-party node schemas. `uint32` describes a numeric range, not a short
display format, and valid values can contain up to ten decimal digits.
Existing workflows saved with the former `uint64` profile remain backend-compatible,
but new node configurations expose only `uint32` and `uint53` because standard
numeric widgets cannot display unsafe uint64 values exactly.

#### Queue and target behavior

* **`timing`:** `before_generation` advances the queue action before assigning
  this prompt; `after_generation` assigns the current value first and then
  advances the next controller value.
* **`queue_action`:** `fixed`, `increment`, `decrement`, or `randomize` controls
  how the controller advances between submitted prompts. `fixed` preserves the
  value, while increment and decrement wrap within the selected width.
* **`distribution`:** `same`, `increment`, `decrement`, or `randomize` controls
  how the applied base is distributed in stable node-ID order. `same` reuses the
  base; increment and decrement offset one bounded value per target.
  `randomize` gives each eligible target an independent bounded seed, so target
  values need not equal `applied_seed`.
* Only literal integer inputs named `seed`, `noise_seed`, or `seed_num` are
  changed. Links, booleans, non-integers, and unrelated inputs are preserved.
* If a prompt contains multiple controllers, the lowest canonical controller
  node ID is authoritative.

`value` and `last_seed` use exact unsigned decimal text for browser readback.
Assignments above JavaScript's safe-integer range remain exact in the backend, but
an unsafe `uint64` target numeric widget is left unchanged rather than displaying
a rounded value. Use `uint53` when the target widget itself must show the same
seed. A target node's own non-fixed
`control_before_generate`/`control_after_generate` setting may also replace its
visible widget with the next seed after prompt submission; set that target control
to `fixed` when comparing its widget directly with `last_seed`.

API prompts work without serialized workflow metadata. When no browser client is
present, callers must resubmit the next controller `value`; the server deliberately
keeps no per-client continuation state. Backend coverage is defined by eligible
nodes present in the submitted prompt. Browser readback follows the full instance
path from the root graph for both open and closed nested subgraphs, so repeated
local IDs do not redirect updates to another instance. Missing widgets, ambiguous
paths, and malformed or excessively deep graphs safely omit readback without
affecting the submitted backend assignment. Readback is also limited to the
workflow that queued the prompt: if another workflow tab is shown when it arrives,
no widget changes, and the submitted seeds are still used. Two tabs opened from the
same saved file share an identity and are not told apart.

See [Global Random Seed](./web/docs/Global_RandomSeed.md) for the compact in-app
input reference.

---

## 4. Image Utilities

### Advanced Resolution Selector

`Advanced Resolution Selector` (`TP_AdvancedResolutionSelector`) is a
ComfyUI Text Processor image utility for choosing a deterministic,
multiple-aligned resolution from a ratio preset or a validated custom ratio.
It is a separate V1 node from Core's native `Resolution Selector`, so existing
Core workflows and node IDs remain unchanged. The node returns dimensions and
diagnostics; it does not create an `IMAGE` or `LATENT` tensor.

#### Presets, direction, and custom ratios

The `aspect_ratio` menu contains one canonical landscape-oriented entry for
each ratio: `1:1`, `9:7`, `4:3`, `19:13`, `3:2`, `7:4`, and `16:9`, plus
`custom`. Select `landscape` or `portrait` separately with `direction`.
Portrait output is produced by transposing the selected ratio; reciprocal
portrait duplicates are not separate menu entries.

Legacy workflows or API prompts that already store `21:9` remain executable in
`fixed` and `randomize` modes, but `21:9` is no longer selectable and is never
sampled by `randomize_all` or `randomize_ratio`.

For `custom`, enter positive integer `custom_ratio_width` and
`custom_ratio_height` values from 1 through 10,000. The pair is reduced to its
canonical label (for example, `6:4` is reported as `3:2`). Custom components
are validated in every mode, even when `randomize_all` or `randomize_ratio` will
not use them.

#### Output modes and reproducibility

| Mode | Ratio selection | Direction selection | Random draws |
| --- | --- | --- | ---: |
| `fixed` | selected preset or custom ratio | selected direction | 0 |
| `randomize` | selected preset or custom ratio | seeded random direction | 1 |
| `randomize_all` | seeded random canonical preset, including `1:1`; `custom` is excluded | seeded random direction | 2, ratio first |
| `randomize_ratio` | one of `9:7`, `4:3`, `19:13`, `3:2`, `7:4`, or `16:9`, excluding `1:1`, `custom`, and legacy `21:9` | selected direction | 1 ratio draw |

The `seed` is an explicit unsigned 32-bit value (`0` through `4,294,967,295`)
with ComfyUI's normal queue control. Identical serialized inputs produce the
same randomized result, and changing the serialized seed changes randomized
selection. The node uses an isolated deterministic stream; this behavior is
not cryptographic randomness and does not alter Python's process-global random
generator. `randomize` and `randomize_all` replace the selected `direction`;
`fixed` and `randomize_ratio` preserve the selected direction. In
`randomize_all` and `randomize_ratio`, the selected ratio and custom values are
not authoritative after their validation step.

#### Megapixels, alignment, and diagnostics

`megapixels` uses a binary `1024 × 1024` target-area unit and accepts `0.1` to
`16.0`. `multiple` aligns both dimensions and accepts values from `8` to `128`
in steps of `4`. Python ties-to-even rounding is preserved while a bounded
candidate search chooses an aligned pair that balances area and aspect-ratio
error. Alignment can therefore make the realized area or ratio differ from the
requested target.

The seven outputs are returned in this order:

1. `width`
2. `height`
3. `resolved_aspect_ratio`
4. `resolved_direction`
5. `actual_megapixels`
6. `pixel_error_percent`
7. `aspect_error_percent`

After a successful execution, the optional frontend extension labels the two
existing resolution ports with the final aligned values (`width: N` and
`height: N`). The labels show the last successful result, are not persisted into
workflow JSON, and gracefully remain static when the extension is unavailable.

`actual_megapixels` is the realized binary area. `pixel_error_percent` is the
signed area difference relative to the target (positive means larger,
negative means smaller). `aspect_error_percent` is the signed difference
between the realized oriented ratio and the selected ratio (positive means
wider, negative means narrower). Neither diagnostic promises exact target area
or ratio after multiple alignment.

#### Examples

- **Fixed landscape preset:** `fixed`, `16:9`, `landscape`, `1.0` megapixel,
  and multiple `8` returns `1368 × 768`, with `16:9` and `landscape` reported.
- **Custom portrait ratio:** `fixed`, `custom`, `portrait`, `3:2`, `1.0`
  megapixel, and multiple `8` returns `840 × 1256`; the resolved label is
  `3:2` and the direction is `portrait`.
- **Randomize:** `randomize`, `4:3`, seed `0`, `1.0` megapixel, and multiple
  `8` preserves `4:3` and resolves the seeded direction as `portrait`, yielding
  `888 × 1184`.
- **Randomize all:** `randomize_all`, seed `0`, `1.0` megapixel, and multiple
  `8` selects `7:4` followed by `portrait`, yielding `776 × 1352`.
- **Randomize ratio:** `randomize_ratio`, `portrait`, seed `0`, `1.0` megapixel,
  and multiple `8` selects `16:9` with the selected direction unchanged, yielding
  `768 × 1368`.
- **Coarse multiple:** fixed `7:4`, `landscape`, `1.0` megapixel, and multiple
  `128` yields `1408 × 768`, `1.03125` actual megapixels, `+3.125%` pixel error,
  and approximately `+4.762%` aspect error; this illustrates why aligned
  outputs should be read together with their diagnostics.

See the [Advanced Resolution Selector in-app help](./web/docs/TP_AdvancedResolutionSelector.md)
for the compact input and behavior reference.

### MiniMax H3 Resolution Selector

Selects a MiniMax H3 video canvas for a Core `Resolution Selector` aspect preset, and an equal-factor first-stage size for two-pass latent upscaling. Registered as `TP_H3ResolutionSelector`. The node only does arithmetic: it returns sizes and a summary, never an `IMAGE` or `LATENT`.

* **Inputs:** `aspect_ratio` (Core's eight preset labels, default `16:9 (Widescreen)`), `final_canvas`, `stage1_mode`, `scale_by`, `target_width`, `target_height`, `stage1_megapixels`, and the advanced `factor_policy`.
* **Final canvas:** `native` (default) is the MiniMax H3 canvas: a 768-pixel short edge and at most 1008 tokens per frame, sides multiples of 32, for example `1344 x 768` for 16:9 and `768 x 1024` for 3:4. `token_cap` (experimental) is the largest canvas with the same aspect and at most 1008 tokens per frame; it differs from `native` only for 1:1 (`992 x 992`), 3:4 (`864 x 1152`) and 4:3 (`1152 x 864`).
* **Stage-1 size:** The first stage is chosen from the sizes on the 32-pixel grid that reach the final size with the same factor (1.1 to 4.0) on both axes, so a latent upscale does not distort the picture. `scale by multiplier` picks the factor nearest `scale_by`, `target dimensions` the size nearest `target_width` x `target_height`, `megapixels` the area nearest `stage1_megapixels` (1 MP = 1024 x 1024 pixels), and `single pass` returns the final size as stage 1. Each mode reads only its own input; the others are ignored. `scale_by` and `stage1_megapixels` are rounded to their 0.01 step first, and ties go to the smaller factor.
* **`factor_policy`:** `3d_trained` limits the choice to the factors 2, 2.25, 2.5 and 4, the ones a 3D latent upscaler was trained on. When a canvas has none (21:9 and the 1:1 `token_cap` canvas), the nearest factor of any kind is used and `info` says so.
* **Outputs:** `width`, `height`, `stage1_width`, `stage1_height`, `upscale_factor` (final divided by stage 1), `stage1_scale` (stage 1 divided by final), `tokens_per_frame` and `info`.
* **Wiring:** Link `width` and `height` to the MiniMax H3 nodes or to a latent upscaler's target dimensions, `upscale_factor` to a scale-by input, `stage1_scale` to a low-resolution scale input, and `stage1_width` and `stage1_height` to the first-pass latent.
* **Example:** 3:4, `native`, `scale by multiplier` 1.33 gives a `768 x 1024` final size and a `576 x 768` first stage (x1.3333).
* **Errors:** An invalid value stops with a short static message; the node never reads files or the network.

### Advanced Image Saver

A professional-grade image export node with advanced quality control and aesthetic filtering.

* **Aesthetic Score Filtering:**
  * Optional support for the **Aesthetic Predictor V2.5** model; install it with `pip install aesthetic-predictor-v2-5`.
  * `calculate_aesthetic_score` enables built-in scoring for each image.
  * Built-in scoring uses a loader that requires trusted remote code, so `allow_aesthetic_remote_code` is disabled by default and must be explicitly enabled before the model will load.
  * `aesthetic_precision` supports `auto`, `bf16`, `fp16`, `fp32`, and `cpu_fp32`; `auto` uses the best supported device/precision and falls back when needed.
  * `keep_aesthetic_model_loaded` controls whether the scorer remains cached after a run.
  * The optional `aesthetic_score` input lets you supply external scores without loading the built-in predictor.
  * Images scoring below `aesthetic_threshold` are filtered from the outputs.
* **Flexible Output Path:**
  * Dynamic path parsing with time formatting (e.g., `[time(%Y-%m-%d)]` → `2025-12-25`).
  * Files are always saved inside the ComfyUI output folder. Write a subfolder as a relative path; with an absolute path, the files go to the output folder itself and the terminal says so.
  * To save to another folder or drive, start ComfyUI with `--output-directory`. The former `allow_absolute_output_path` option is retired and ignored; it stays only so that saved workflows keep their values.
  * Auto-create directories if they don't exist.
* **Smart Filename Generation:**
  * Customizable `filename_prefix`, `filename_delimiter`, and `filename_number_padding`; path separators in the delimiter become `_` and characters that are invalid in filenames are removed.
  * Each file is written only after its final path is confirmed to stay inside the chosen output folder.
  * Auto-increment counter with conflict detection.
  * `filename_number_start` switches between number-first and number-last formats (`0001_prefix` vs `prefix_0001`).
  * `overwrite_mode = prefix_as_filename` uses the prefix as a static filename.
* **Multi-Format Support:**
  * **PNG**: Stores node-controlled metadata through PngInfo.
  * **JPEG/JPG**: Quality control (1-100) with DPI settings.
  * **WebP**: Lossless mode support with EXIF metadata storage.
  * **BMP/TIFF**: Additional fallback formats.
* **Metadata Management:**
  * `metadata_mode` controls `full / minimal / none`.
  * `embed_workflow` controls whether ComfyUI-restorable `prompt` / `workflow` graph data is written where supported.
  * When workflow embedding is disabled, saved metadata will not include ComfyUI-restorable `prompt` or `workflow` graph entries.
  * `minimal` mode preserves the current `parameters` summary for downstream metadata readers.
  * JPEG/JPG metadata support is intentionally limited; use PNG or WebP when metadata must be read back.
  * WebP: Stores metadata in EXIF tags (Make/ImageDescription).
* **Output Control:**
  * **Three Outputs**: `filtered_images` (IMAGE), `files` (paths), `scores` (aesthetic scores).
  * Optional preview toggle for headless workflows.
  * Returns only images that pass aesthetic threshold for downstream nodes.
* **Empty input:** `on_empty_image` set to `skip` (default) saves nothing and outputs no image when the upstream image is empty, with a terminal warning instead of stopping the workflow; `error` stops with an error.

### Image Cropper

A handy utility to crop images directly within your workflow.

* **Targeted Cropping:** Crop by fixed side length, aspect ratio, alignment, and XY offsets.
* **Mask-guided Centering:** Can use an optional mask to bias the crop center toward the masked subject.
* **Optional Rescaling:** Can rescale the cropped result by longest side, shortest side, width, or height.
* **Batch Processing:** Supports cropping for image batches; empty batches pass through, and crop and resize sizes never drop below one pixel.
* **Empty input:** `on_empty_image` set to `skip` (default) outputs no image when the upstream image is empty, with a terminal warning instead of stopping the workflow; `error` stops with an error.

### Resize Image Advanced

Resize image batches with direct size controls, aspect-ratio target calculation, and optional mask alignment.

* **Node ID:** Registered as `ResizeImageAdvanced` with display name `Resize Image Advanced`.
* **Resize Modes:** Use explicit width/height or automatic aspect-ratio sizing with `original`, `custom`, and common presets.
* **Scale Targets:** `scale_to_side` supports longest side, shortest side, width, height, and total kilo-pixel targets.
* **Fit Modes:** Supports `fill`, `stretch`, `resize`, `letterbox`, `pad`, `pad_edge`, `pad_edge_pixel`, `pillarbox_blur`, `crop`, and `total_pixels`.
* **Methods and Device:** Preserves KJ-style `nearest-exact`, `bilinear`, `area`, `bicubic`, `lanczos`, and optional `nvidia_rtx_vsr` methods, plus CPU/GPU device selection. RTX VSR requires a compatible NVIDIA VFX runtime and GPU.
* **Background Fill:** `background_color` controls letterbox/pad canvas fill.
* **Multiple Alignment:** `round_to_multiple` keeps the final size divisible by a selected integer, covering the original KJ `divisible_by` behavior.
* **Mask Alignment:** Optional `MASK` input is resized, cropped, or padded with the image and returned as an aligned mask.
* **Workflow Helpers:** Returns `IMAGE`, final `width`, final `height`, and aligned `MASK` outputs.
* **Empty input:** `on_empty_image` set to `skip` (default) passes an empty upstream image on as no image, no mask and 0 x 0 with a terminal warning instead of stopping the workflow; `error` stops with an error.

### Image and Mask IO

Image and mask IO utilities for workflows that need to load batch images or persist mask data.

* **Load Image Batch:** Loads one static `IMAGE` from a directory by `path` + relative `pattern`, with single, incremental, or seeded-random selection. The directory must be one of the [allowed image folders](#allowed-image-folders). When ComfyUI validation hooks are available, invalid folders, empty matches, unsafe patterns, and out-of-range fixed indexes are reported before execution. In `incremental_image` mode every queued prompt loads the next image, so the nodes after it run every time; `single_image` and `random` stay cached. `path`, `pattern`, and `index` can also come from another node. Registered as `LoadImageBatch`.
* **Save Mask:** Writes masks to the ComfyUI output directory as PNG files, reports them to the ComfyUI preview UI, and returns the original `MASK` unchanged for downstream chaining. With `on_empty_mask` set to `skip` (default), an empty upstream mask saves nothing and prints a terminal warning instead of stopping the workflow; `error` stops with an error.
* **Load Mask:** Loads supported image files from the ComfyUI input directory and converts them to `MASK`. An API prompt may also name a file in another [allowed image folder](#allowed-image-folders).
* **ComfyUI Integration:** Uses ComfyUI input/output path helpers when available.

### Allowed image folders

`Load Image Batch`, `Load Mask`, and the `folder` mode of `Advanced Image Loader` read only inside these folders:

* the ComfyUI input, output, and temp folders;
* folders listed in `image_folders.txt` in this node pack's folder.

**The list file.** Copy `image_folders.example.txt` to `image_folders.txt` in the same folder (`ComfyUI/custom_nodes/<this pack's folder>/`), add one full path per line, save the file as UTF-8, and run the workflow again. No restart is needed. Lines that start with `#` and empty lines are ignored, and quotes around a path are allowed. Subfolders are included.

```text
D:\photos
\\nas\photos
```

* **Docker and cloud hosts:** Put or mount the list file into this node pack's folder, and write the paths as the container sees them.
* **This is a trust decision:** Everybody who can reach this ComfyUI can read the images in a listed folder. A workflow or an HTTP request cannot add folders.
* **Entries:** Use absolute folders. A network share such as `\\nas\photos` is allowed. A whole drive (also written as `D:\...`), the file system root, relative entries, and `\\?\` or `\\.\` names are ignored with a terminal warning. A list file that cannot be read, is not UTF-8, or is larger than 64 KiB adds no folder.
* **Updates:** `git pull` and a version switch in ComfyUI-Manager keep your `image_folders.txt`. Uninstalling or reinstalling the pack removes its folder, and the list with it. Do not edit the example file, because an update replaces it.
* **Links:** A link that leads out of the allowed folders is not followed.

Workflows that change with this rule:

* A `path` outside the allowed folders stops with an error until the folder is listed. So does a `path` with a `..` part, or a whole drive.
* **Without an error:** A relative `path` such as `cats` used to mean `<working directory>/cats`. When that folder is not allowed and `input/cats` exists, the node now reads `input/cats`. Check workflows that use relative paths.
* A `path` such as `input/cats` no longer works if `--input-directory` moved the input folder; use `cats`.
* On ComfyUI 0.22.3, `Load Mask` no longer accepts a name with `..` or an absolute name outside the allowed folders.
* On Linux and macOS, `Load Mask` no longer accepts a file name with a colon as its second character, such as `a:b.png`.

### Base64 to Image

Decodes base64 image text, with or without a `data:image/...;base64,` prefix, into `image`, `mask`, `width`, `height`, `loaded`, and `status` outputs. It also works the other way: an image connected to `encode_image` is given out as base64 text. One run can do either or both, and a failure of one direction leaves the other whole. Registered as `TP_Base64ToImage`.

* **Strict input:** Only the standard base64 alphabet is accepted; ASCII whitespace and line breaks are ignored and missing padding is restored. Any other character, URL-safe text, or a malformed prefix is rejected instead of being silently dropped.
* **Bounded decoding:** Input text, decoded bytes, and image pixels are capped (128 MiB of text, 64 MiB of image data, 8192 x 8192 pixels). The pixel cap is checked from the image header and holds even if another node disables Pillow's own limit.
* **Formats:** PNG, JPEG (including multi-picture JPEG, primary image only), WebP, GIF (first frame), BMP, and TIFF. EXIF orientation is applied, 16-bit images are normalized, and 32-bit integer or float images are refused.
* **Mask:** Built from the alpha channel or palette transparency, `1` where transparent; all zeros when the image has no alpha.
* **Never stops the workflow:** Empty or invalid input prints one warning in the terminal and returns `loaded = False` with a `status` code (`empty`, `invalid_base64`, `too_large`, `invalid_image`, `pixel_limit`, or `error`). The warning never contains the input text.
* **`encode_image` and `encode_mask`:** The image (the first one of a batch) is written as `encode_format` `PNG` (default, lossless), `JPEG`, or `WEBP`; `encode_quality` (1 to 100, default 95) applies to JPEG and WEBP. The mask is stored as transparency, `1` meaning transparent; JPEG has none. No metadata is written. Used only to encode, the node needs no `base64_text` and prints nothing about it.
* **Encode outputs:** `base64` (one line), `data_uri`, `mime_type`, and `encode_status` (`off`, `ok`, `empty`, `invalid_image`, `invalid_mask`, `invalid_option`, `too_large`, or `error`). The size is never changed: an image beyond the pixel cap, the format's largest side (65500 for JPEG, 16383 for WEBP), or 64 MiB encoded gives `too_large`.
* **Text size:** Base64 text is about a third longer than the file. ComfyUI keeps it in memory like every output, and a preview or a text-saving node stores all of it.
* **`on_failure`:** `skip` (default) outputs no image and no mask, with `width` and `height` 0. Optional image inputs, such as the MiniMax H3 reference images, then behave as if nothing were connected, so a failed decode does not influence generation. The image nodes of this pack skip an empty image by default (`on_empty_image`, or `on_empty_mask` in `Save Mask`); nodes from other packs that require an image may stop with an error. `placeholder` outputs a black 64 x 64 image and an empty mask that every node accepts, but a model treats the placeholder as a real image.

### Advanced Image Loader

Loads one image from an uploaded file, from base64 text, or from a folder into `image`, `mask`, `width`, `height`, `loaded`, `status`, and `filename` outputs. Registered as `TP_AdvancedImageLoader`. It decodes images exactly like `Base64 to Image`, with the same formats, limits, and mask rules.

* **`input_mode`:** `upload` (default) loads the file selected in `image`; `base64` decodes `base64_text`; `folder` loads the next image of `folder_path`. All inputs stay visible, and those that the mode does not use are ignored.
* **`image`:** Lists the image files at the top level of the ComfyUI input folder. Use the upload button, drag and drop, or paste. A file name may include a subfolder, and a space plus `[output]` or `[temp]` at the end, such as `picture.png [output]`, selects that ComfyUI folder. Files outside the input, output, and temp folders are never read.
* **`folder_path`:** A name below the input folder such as `cats` (`.` is the input folder itself), with `[output]` or `[temp]` at the end for those folders, or an absolute name inside one of the [allowed image folders](#allowed-image-folders). Only the image files directly in the folder are used.
* **Every prompt loads the next image:** In `folder` mode the node and everything after it run on every queued prompt.
* **`folder_order`:** `random` (default) gives every image once before any comes again, and never the same one twice in a row when there is more than one. `sequential` goes by file name, with numbers by value (`img2` before `img10`) and without regard to case. Added and deleted files are taken into account.
* **`folder_restart`:** Change the number to start the folder over.
* **`filename`:** The name of the loaded file without its folder, in `upload` and `folder` mode, also when the file is broken or too large; otherwise empty.
* **Position in a folder:** Kept in memory, so it starts over when ComfyUI restarts. An image counts as used once it is chosen, even if the file is broken or the prompt fails later. Two workflows whose loader has the same node number, folder, order, and restart number share one position; give them different `folder_restart` numbers. A node that a loop creates anew in every pass starts over each time.
* **Changed files:** Replacing a file under the same name reloads it on the next run.
* **Never stops the workflow:** When no image can be loaded, the node prints one warning in the terminal and returns `loaded = False` with a `status` code (`empty`, `file_not_found`, `invalid_base64`, `too_large`, `invalid_image`, `pixel_limit`, `folder_not_found`, `no_images`, or `error`). The warning never contains the file name, the folder, or the text.
* **`on_failure`:** `skip` (default) outputs no image and no mask, with `width` and `height` 0. `placeholder` outputs a black 64 x 64 image and an empty mask, which a model treats as a real image.
* **API prompts:** The `image` key is always required, also in `base64` and `folder` mode; use an empty string there.
* **Animations:** Only the first frame is loaded.

### Image Concat Advanced

Concatenate images from a batch (or list) into a directional grid.

* **Direction:** `left_to_right / right_to_left / top_to_bottom / bottom_to_top`.
* **Wrap Limit:** `max_images_per_line` controls when the layout wraps to the next row or column.
* **Resize:** Each cell uses the first image size; other images are resized to fit while keeping aspect ratio.
* **Blank Fill:** Incomplete final rows or columns are filled with blank cells.
* **Output Channels:** Force `rgb` (default), `rgba`, or `auto`.
* **Empty input:** `on_empty_image` set to `skip` (default) leaves empty upstream images out of the grid, and outputs no image when all of them are empty, with a terminal warning; `error` stops with an error.

### Add Text to Image

Renders text onto images with advanced formatting options.

* **Adaptive Text Layout:** `auto_adapt` wraps and shrinks text to fit both width and height; the non-adaptive path truncates with ellipsis.
* **Flexible Placement:** Supports center/corner anchors, margins, text-box or full-width-strip backgrounds, and per-line spacing.
* **Batch Support:** Can process image batches; text labels loop automatically if fewer than images.
* **Font Fallbacks:** Handles missing stored font names by resolving compatible fonts from the current environment when possible.
* **Compatibility:** Outputs standard RGB images for downstream image/video nodes.
* **Empty input:** `on_empty_image` set to `skip` (default) outputs no image when the upstream image is empty, with a terminal warning. `placeholder` restores the earlier black 64 x 64 image, which a model treats as a real image.

#### Add Text to Image vs Core TextOverlay

Newer ComfyUI Core releases include `TextOverlay`, a simpler option for applying the same text across a batch with the default font, image-relative text size, top/bottom placement, horizontal alignment, color, and an optional black outline. Add Text to Image is intended for workflows that need selectable fonts, per-image labels, 7 anchor positions, pixel-level margins and spacing, RGBA box or strip backgrounds, and adaptive wrapping/shrinking or ellipsis truncation. `TextOverlay` was added after the validated Desktop floor, so it may not be available on older supported hosts.

---

## License

This project is licensed under the MIT License. See `LICENSE` for details.

<details>
<summary><strong>Click to see handy Regex Patterns (Cheat Sheet)</strong></summary>

### 🧹 Basic Cleaning

| Goal | Regex Pattern | Description |
| :--- | :--- | :--- |
| **Remove Extra Spaces** | `\s+` | Replaces multiple spaces with a single space. |
| **Remove Non-English** | `[^a-zA-Z0-9,\.\s]` | Removes everything except English letters, numbers, commas, and dots. |
| **Remove Digits/Numbers** | `\d+` | Removes all numbers (e.g., weights or unintended seeds). |
| **Clean Line Breaks** | `[\r\n]+` | Replaces new lines with commas (useful for flattening lists). |

### 🔍 Advanced Extraction & Filtering

| Goal | Regex Pattern | Description |
| :--- | :--- | :--- |
| **Remove HTML Tags** | `<[^>]*>` | Cleans up text scraped from websites (removes div, br tags, etc.). |
| **Remove Weight Brackets** | `\(([^)]*:\d+(?:\.\d+)?)\)` | Removes standard prompt weights like `(word:1.2)`. |
| **Extract Email** | `[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}` | Extracts email addresses from mixed text. |
| **Match Wildcards** | `__\w+__` | Matches typical wildcard syntax like `__character__`. |

</details>
