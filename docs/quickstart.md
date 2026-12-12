# Your first drawing

[Installation](installation.md) · [API reference](api-reference.md) · [Troubleshooting](troubleshooting.md)

Keep Krita open with the plugin enabled. Run the commands below from the **repository root** using an external Python interpreter. If you have only the ZIPs, use `python scripts/client.py` from the extracted Skill folder in place of `python skill/krita-agent-bridge/scripts/client.py` and skip the source examples.

## Check the connection

```shell
python skill/krita-agent-bridge/scripts/client.py status
python skill/krita-agent-bridge/scripts/client.py list_documents
```

The client prints one JSON object per call. Check `ok` before reading `result`. For a 1.1.0 installation, expect `result.version` to be `"1.1.0"` and `result.protocol` to be `1` in the status response. An empty document list or `result.ai.ready` set to `false` is fine for this tutorial.

If you get `choose_session`, find the session ID in Krita under **Tools → Scripts → Krita Agent Bridge**. Close the dialog, replace `SESSION_UUID` below with the actual ID and add the same option to each subsequent command.

```shell
python skill/krita-agent-bridge/scripts/client.py status --session SESSION_UUID
```

## Draw a layered scene

Run [hello_krita.py](../examples/hello_krita.py) with a **new** filename in an existing, writable directory.

```shell
python examples/hello_krita.py --output hello-krita.png
```

You should see a new document named **Sunset Passage** with separate sky, mountain, water reflection and boat layers. Open `hello-krita.png` to check the exported scene. Toggle the **Last ferry** layer in Krita to see how the boat was drawn. The PNG is a flattened export. Save the open document as a KRA in Krita to keep the layers.

Two more examples each create a fresh document and leave it open.

| Command | What to look for |
| --- | --- |
| `python examples/layer_editing.py --output fish.png` | The [layer example](../examples/layer_editing.py) duplicates a fish, moves the copy and undoes and redoes a color adjustment. |
| `python examples/brush_outline.py --output sticker.png` | The [brush example](../examples/brush_outline.py) traces a mushroom onto a separate ink layer. Install Pillow with `python -m pip install Pillow` and enable Krita's `b) Basic-1` preset first. |

## Inspect a document from the terminal

1. Run `python skill/krita-agent-bridge/scripts/client.py list_documents`. Match the document by name, path and active state. If you have no open documents, create one in Krita first.
2. Save the JSON below to `target.json` as UTF-8. Replace the **entire** string value with `result.documents[i].document` from your chosen entry, keeping any braces included in that ID.
3. Run the commands following the JSON to list the layers and create a temporary preview. Open the returned preview path and check that it shows the right artwork.

```json
{"document": "{YOUR_DOCUMENT_UUID}"}
```

```shell
python skill/krita-agent-bridge/scripts/client.py list_layers --file target.json
python skill/krita-agent-bridge/scripts/client.py preview --file target.json
```

Document IDs identify one open instance of a drawing. Rediscover them after closing and reopening a file. Use a layer's `layer` ID from the current tree. Two layers can have the same name.

## Discover the installed API

Run `python skill/krita-agent-bridge/scripts/client.py describe` for the supported operations grouped by category. To inspect one method, save the following object as `method.json`.

```json
{"method": "fill_shape"}
```

```shell
python skill/krita-agent-bridge/scripts/client.py describe --file method.json
```

The response shows fields, an example and any conditions or operation variants. Replace example IDs with live values before editing. Files avoid shell-specific quoting. The CLI also accepts `--file -` for UTF-8 JSON on standard input and `--json` for an inline object.

## Before editing your own work

- **Pick a target.** Use `activate_document` before native painting and canvas tools. Choose a static sRGB RGBA/U8 paint layer for raw pixel edits. Brush and gradient IDs come from `list_resources`. Use canvas coordinates in pixels. Brush pressure and opacity use 0–1, while `update_layer.opacity` uses 0–255.
- **Check the image.** Use `preview` for appearance. For raw pixels, read `read_region` with `source="pixels"` and pass the returned `fingerprint` as `expected` to `write_region`. For a transparency mask, use its UUID and `source="mask"`. An omitted edit mask follows the current selection. With no selection, the entire rectangle is eligible for writing.
- **Track requests.** Give each intended change a fresh UUID via `--id`. Keep the exact method, parameters, request ID and session. If the client times out, [check that request](troubleshooting.md#timeouts-and-retries) before sending a new change.
- **Keep edit IDs.** Record `result.edit` when returned. Use `undo_edit` with that edit ID, newest first for the document. Use `redo_edit` in the reverse order with the same edit IDs. Each undo or redo is itself a new request. A write with `changed=false` adds no edit and preserves redo history.
- **Save a durable copy.** Use `save_copy` for a layered KRA without changing the active document's path, or `export_png` for a rendered PNG. Supply a fresh absolute path for each. `save_document` can write back to the current file. Use it only when that is the intended result.

For more detail, see the [API reference](api-reference.md), [native editing guide](../skill/krita-agent-bridge/references/native-editing.md) and [outline guide](../skill/krita-agent-bridge/references/outlines.md).
