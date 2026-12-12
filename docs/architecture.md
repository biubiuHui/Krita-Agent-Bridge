# Architecture

The external Python client exchanges local JSON files with a Krita extension. Krita owns the documents and executes drawing operations on its UI thread. The optional [Skill](../skill/krita-agent-bridge/SKILL.md) packages the same client with agent guidance and an outline helper. [Security and privacy](../SECURITY.md) describes who can use the bridge.

## A request through protocol 1

1. [client.py](../krita_agent_bridge/client.py) chooses the explicit `--session`, otherwise looks for an existing request or receipt with the same UUID before considering live sessions. Ambiguous choices return `choose_session`. A `live` marker older than 45 seconds is stale.
2. The client publishes a UTF-8 JSON object containing `protocol`, `id`, `method`, `params` and `expires` to `sessions/<session>/inbox/<id>.json`. Publication preserves any existing request with that ID. The envelope is limited to 4 MiB.
3. [extension.py](../krita_agent_bridge/extension.py) polls every 150 ms with a Qt timer. It handles at most one request per tick and guards against re-entry. Directory enumeration gives no ordering guarantee. Wait for a response before submitting a dependent edit.
4. The extension reserves the request ID by writing a receipt containing a SHA-256 digest of the method and parameters. It checks the protocol, ID and deadline, validates fields via [catalog.py](../krita_agent_bridge/catalog.py) and dispatches the operation. `describe` exposes the installed catalog.
5. The extension atomically replaces the receipt with the digest and response, then removes the inbox entry. The response contains `id`, `session`, `ok` and either `result` or `error`. On idle ticks, [storage.py](../krita_agent_bridge/storage.py) advances cleanup of previously closed sessions.

## Failure and recovery

An existing receipt prevents another execution of the same ID in that session. The client returns the saved response for matching arguments and `id_conflict` for a different digest. The digest covers parameter values, including paths. It does not hash the contents of referenced files.

`expired` means execution never started. A client `timeout` can occur during a running operation. A crash after reservation can leave only the digest, with the artwork already changed. An invalid file may fail before a receipt exists. [Retry the original request](troubleshooting.md#timeouts-and-retries) with the same session, ID and arguments. If the outcome remains uncertain, inspect the document and outputs before making further changes.

## Code map

Modules live under [krita_agent_bridge/](../krita_agent_bridge).

| Area | Responsibilities |
| --- | --- |
| `documents.py`, `canvas.py` | Track document IDs for each open lifetime, resolve nodes, route canvas operations and connect edits to history. |
| `layer_ops.py`, `native_layers.py`, `layer_style.py` | Edit the layer tree, masks, fill and filter nodes, and native layer effects. |
| `canvas_paint.py`, `paint_state.py`, `native_tools.py` | Manage active views, presets, brushes, shapes and native UI tools. |
| `canvas_regions.py`, `pixel_math.py`, `editing.py` | Handle selections, pixel blending, clipboard operations, adjustments, transforms and geometry. |
| `canvas_io.py`, `documents.py` | Stage new PNG and KRA exports, publish without replacing existing targets, and handle explicit saves to the current document. |
| `diffusion.py` | Submit optional local AI jobs asynchronously, track candidates and check the target before applying results. |

## Two kinds of history

A **request ID** identifies a disk receipt. An **edit ID** identifies an in-memory undo or redo entry for one open document. A successful response can have no edit. An unchanged write with `changed=false` preserves the redo branch.

- [history.py](../krita_agent_bridge/history.py) maintains per-document order and a shared snapshot budget. It keeps up to 32 entries per document, evicting older entries under pressure at about 128 MB. Closing the document discards its history.
- [paint_history.py](../krita_agent_bridge/paint_history.py) captures a known paint footprint or the union of canvas and layer bounds. It compresses before and after pixels and checks context and hashes before replay. It can fall back to pixel restoration when native replay is unavailable.
- `native_history.py` and `style_undo.py` associate edits with Krita's undo stack. Document geometry and layer styles need matching native entries. Intervening changes can prevent undo.

## Packaging and tests

[build.py](../build.py) synchronizes the Skill client from the plugin source and builds two ZIPs from explicit file lists. `--release` adds a source archive and SHA-256 checksums.

[Developer checks](installation.md#developer-checks) cover protocol, catalog, history, storage and pixel math in standard-library tests. Pillow adds outline geometry tests. [native_smoke.py](../tests/native_smoke.py) loads the packaged code in a separate Krita runner. `--gui` adds native window, brush, clipboard and layer-style checks. AI candidate tests use simulated results. Live generation remains unverified.
