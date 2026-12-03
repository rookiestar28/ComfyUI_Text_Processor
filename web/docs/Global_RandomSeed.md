# Global Random Seed

Applies one bounded seed across recognized literal seed inputs in the submitted
prompt without requiring workflow connections.

## Inputs

- `value`: Current seed stored as an exact unsigned decimal string.
- `seed_width`: Uses `uint32` by default for consumers limited to
  `0..4294967295`; `uint53` is the largest selectable range that remains exact in
  standard JavaScript numeric widgets (`0..9007199254740991`). Existing workflows
  saved with the former `uint64` profile remain backend-compatible, but new node
  configurations no longer offer that unsafe display range.
- `timing`: Applies the queue action before this generation or advances it after
  this generation.
- `queue_action`: Keeps, increments, decrements, or randomizes the controller
  value.
- `distribution`: Reuses, increments, decrements, or independently randomizes one
  seed per target node.
- `last_seed`: Exact decimal readback of the seed applied to the latest submitted
  prompt.

## Behavior

The lowest controller node ID is authoritative when a prompt contains multiple
controllers. Target nodes are processed in stable node-ID order. Only literal
integer inputs named `seed`, `noise_seed`, or `seed_num` are changed; links,
booleans, non-integers, and unrelated inputs are preserved.

Prompt assignment is performed by the backend and does not require serialized
workflow metadata or an open browser. Browser readback uses exact decimal strings.
Target widgets are synchronized only when the assigned value is exactly safe as a
JavaScript number. An unsafe `uint64` target widget is left unchanged instead of
being rounded; use `uint53` when visible target-widget synchronization is required.
Readback updates widgets only in the workflow that queued the prompt. If another
workflow tab is shown when the readback arrives, no widget changes; the queued prompt
still uses the assigned seeds, and the widgets update on a later readback that arrives
while that tab is shown.

For Inspire RandomNoise, `noise_seed` participates in global propagation, while
`internal_seed` and `variation_seed` are independent fields and remain unchanged.
