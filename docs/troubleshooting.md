# Troubleshooting

[Installation](installation.md) · [Quickstart](quickstart.md) · [API reference](api-reference.md)

From the repository root, run `python skill/krita-agent-bridge/scripts/client.py status`. From the extracted Skill folder, run `python scripts/client.py status`. If `ok` is false, read `error.code` and `error.message`. Keep the request ID and the session ID for any operation that might have changed artwork or created a file.

## Can't connect

| Symptom | What to check |
| --- | --- |
| The plugin is missing | Import the intact Krita plugin ZIP. Confirm Python plugin support, enable **Krita Agent Bridge** in Python Plugin Manager and restart Krita. The Skill ZIP belongs outside Krita. |
| `python` or `client.py` can't be found | Use an external Python 3.11 installation. Check the current directory and use the matching command above. On Windows, try `py -3.11` in place of `python`. |
| `offline` | Confirm the plugin's **Connection status** under **Tools → Scripts → Krita Agent Bridge**. Close dialogs, wait for Krita to finish any long operation, then check `status`. The client treats a heartbeat older than 45 seconds as offline. Check that the client and Krita share an account and [state folder](installation.md#state-folder-and-permissions). |
| `choose_session` | Match the session ID in the status dialog to one of the IDs returned. Pass `--session SESSION_UUID` with that ID on every command. It changes when Krita restarts. |
| `unknown_method` or `invalid_params` | Check `result.version` from `status`, then inspect the running plugin's `describe` output. Look for `details.conditions` and `details.variant_parameters`. Supply one UTF-8 JSON object via `--file`. |
| `request_too_large` | The entire request, including its envelope, must fit in 4 MiB. Split the work into smaller independent operations. |

## Timeouts and retries

A `timeout` means the client stopped waiting. The operation might still finish. The default wait is 60 seconds. **Avoid retrying a write with a fresh ID until you have checked the outcome.**

1. Keep the original method and arguments, including any referenced input files. The timeout message includes `--id` and `--session`.
2. Run the **same single request** with those two IDs. You may increase `--timeout` in seconds. A completed request returns its saved response. Do not restart the whole example script to recover one step.
3. If Krita closed or the outcome remains unknown, inspect the actual document, exported files and any AI jobs. A new session has a different identity. Confirm what still needs doing before issuing a new request.

For instance, if a `save_copy` command timed out, use the **original unchanged** `copy.json` and substitute the two IDs from that command's timeout message.

```shell
python skill/krita-agent-bridge/scripts/client.py save_copy --file copy.json --id REQUEST_UUID --session SESSION_UUID --timeout 120
```

| Code | Meaning and next step |
| --- | --- |
| `id_conflict` | The request ID is associated with different arguments. Recover the original request first. Use a fresh ID only for an intentional new operation. |
| `expired` | The request expired before execution. Once Krita is responsive, recheck the target and issue a new request if needed. |
| `receipt_expired` | The original request succeeded and the detailed response has since been compacted. Check the result on disk or in the artwork. |

## Working on the right canvas

- **`document_unavailable` or `layer_unavailable`** — Call `list_documents` and `list_layers` again. A file reopened at the same path has a new document ID. After `merge_down`, use the returned merged layer ID.
- **`active_view_required`** — Show the target canvas in Krita or call `activate_document`. Native brushes, fill, gradient, color sampling, contiguous selection and document sizing use an active view. Native style and size undo also depend on Krita's Undo History.
- **`layer_locked` or `alpha_locked`** — Check the layer and its parents. Choose an editable copy. For a pixel write that should retain opacity, use `alpha="preserve"`.
- **`pixel_conflict`, `style_conflict` or `edit_conflict`** — Read the current region, style or layer tree and compare it with what you intended to change. Keep intervening edits. Recompute the proposed change against the new state.
- **Unsupported pixel operations** — Choose a static standard sRGB RGBA/U8 paint layer. Use a rendered preview to inspect other color spaces. To merge down, select adjacent visible static paint layers in one group with normal blending, full opacity, no inherited alpha, child masks or layer effects.

## Large images and undo

- A reversible paint snapshot is limited to 20 million pixels. Shape fills and in-canvas selection fills can use local snapshots on ordinary paint layers. A short brush stroke or wraparound painting may still require a full snapshot. Try a smaller working copy or a bounded fill when appropriate.
- `selection_out_of_bounds` means the transform would clip selected pixels. Expand the canvas or reduce the transform first. `geometry_reverted` indicates a verified rollback. With `geometry_uncertain`, stop editing and check dimensions, a fresh preview and Krita's undo history.
- `edit_order` means another edit must be undone or redone first. Use `result.edit` from an actual change. A request UUID serves a different purpose. `edit_unavailable` can mean the edit has been evicted. The bridge retains up to 32 edits per document with a shared budget of about 128 MB. Closing a document or restarting Krita ends its history. Undo does not remove exported files.

## Missing or changed files

- **`file_exists`** — Choose a new PNG or KRA name in a writable directory. The examples accept relative output paths. Raw API file paths must be absolute. On non-Windows systems the state and export locations need hard-link support.
- **`path_conflict` or `file_conflict`** — Refresh the document information and check the current on-disk revision before saving. Use `save_copy` with a new KRA path to preserve both versions. `save_document` supports first save to a new KRA or writing back to the current KRA or a compatible ORA.
- **Missing preview** — Automatic previews may be removed after seven days following a clean shutdown. Use an explicit output path for files you need to keep.

## Optional components

- **`No module named PIL`** — Install Pillow with `python -m pip install Pillow` in the external interpreter running the brush helper. The brush example also needs the `b) Basic-1` preset.
- **AI is unavailable** — Normal editing can continue. For inpainting, use `ai_status` and check [the AI setup guide](../skill/krita-agent-bridge/references/ai-diffusion.md). The adapter's live generation path has yet to be verified end to end.

If you report a problem, include the OS, Krita version, plugin and client versions, and a minimal reproduction with a new document. Redact local paths, artwork and identifiers. See [Contributing](../CONTRIBUTING.md) and [Security](../SECURITY.md).
