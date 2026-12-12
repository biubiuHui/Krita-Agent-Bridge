# Changelog

## 1.1.0 (2026-12-12)

Protocol 1 retains all 43 method names. Windows with Krita 5.3.4 is the native test environment. The optional AI adapter has been tested with simulated candidate results.

### Drawing and editing

- Reject selected-pixel transformations that would clip the selection. Distinguish a rolled-back resize from a result that needs manual inspection.
- Skip empty edits so unchanged writes preserve redo. Limit each document to 32 history entries with a shared soft budget of 128,000,000 bytes. Check for conflicts before replaying edits.
- Capture local bounds for eligible shape fills and compress the changed pixels. Preserve soft masks and alpha when blending.
- Keep native tool lookup on the current canvas when the Krita window loses focus.

### Client and local state

- Group commands by task in `describe` and expose conditional parameter rules. Use `status` with `include_styles=false` to omit the AI style list.
- Reject empty session or request IDs and oversized standard input. Preserve request IDs and digests when compacting old results.
- Clean up eligible, unchanged previews from closed sessions after seven days. Large successful receipts may be compacted after 30 days. See [retention details](SECURITY.md#what-remains-on-disk).

### Distribution and development

- Add bilingual entry points, three runnable examples, a generated API reference, contribution and security guides, and the GPL-3.0-only license.
- Separate history bookkeeping, pixel snapshots, pixel math and session maintenance from the Krita dispatch layer.
- Validate package contents, rebuild from an isolated source bundle and produce SHA-256 sums. Add portable tests and a draft release workflow.

## 1.0.0 (development build)

Introduced the Krita extension and standalone agent Skill using protocol 1.
