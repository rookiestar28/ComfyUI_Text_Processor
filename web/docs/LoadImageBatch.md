# Load Image Batch

Loads a single image from a validated directory batch using fixed-index,
incremental, or seeded-random selection.

## Inputs

- `mode`: Selects fixed index, per-label incremental state, or deterministic random
  choice.
- `seed`: Seed used by random mode.
- `index`: Zero-based position used by single-image mode.
- `label`: State key that keeps different incremental loaders independent.
- `path`: Directory containing the batch. It must be an allowed folder; see below.
- `pattern`: Filename glob applied inside the directory; traversal and nested path
  patterns are rejected.
- `allow_RGBA_output`: Preserves alpha when present instead of returning RGB only.
- `filename_text_extension`: Includes or removes the extension in the filename output.

## Allowed folders

The node reads only inside the ComfyUI input, output, and temp folders, and inside
folders named in one of two places, which add up:

- `image_folders.txt` in this node pack's folder, one full path per line. Copy
  `image_folders.example.txt` to start. It is read at every run, so no restart is
  needed.
- The `TEXT_PROCESSOR_IMAGE_FOLDERS` environment variable (separated by `;` on
  Windows and `:` elsewhere), read once when ComfyUI starts.

Everybody who can reach this ComfyUI can read the images in a listed folder, and a
workflow cannot add folders.

A path outside these folders stops with an error. A relative path such as `cats`
reads `input/cats` unless `<working directory>/cats` is itself allowed.

## Behavior

Only supported static image files that match `pattern` are considered. Incremental
mode advances independently for each `label` and wraps within the current file list.
It runs on every queued prompt, so the nodes connected after it run again too.
`path`, `pattern`, and `index` can also come from another node; they are then
checked when the node runs.
Random mode uses `seed` for repeatable selection. The outputs are the decoded image
tensor and selected filename text.
