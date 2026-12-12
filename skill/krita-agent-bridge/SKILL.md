---
name: krita-agent-bridge
description: Draw and edit layered artwork in a local Krita session using native brushes, selections, masks, gradients, transforms, styles and PNG/KRA export. Supports optional local AI Diffusion inpainting on request. 通过本机 Krita 使用原生笔刷、选区、蒙版、渐变、图层 FX 和描边，分层调色、导出或按需局部重绘。
---

# Krita Agent Bridge

Run `python scripts/client.py status` from this Skill's directory. Pin the returned session with `--session` and inspect `list_documents` and `list_layers` before editing. Use `describe` to discover operations and `--file` for UTF-8 JSON parameters. Only request AI refinement when the user asks for it.

For a write, generate a UUID for `--id`. After a timeout retry only the same request with that ID, session and arguments. Keep the returned edit ID for undo. Preview changes, use new absolute paths for `save_copy` and `export_png`, and use `save_document` only for an intended save to the original file or a first save.

## 使用方法

从本 Skill 目录运行配套的 Python 客户端。用 `status` 确认目标 Krita 实例和插件版本，再用 `describe(method=...)` 查参数、示例和 `details.variant_parameters` 中的操作变体。[Python 客户端](scripts/client.py)

下面的 PowerShell 示例读取当前画稿的图层。多个实例同时运行时，按 `choose_session` 返回的选项给 `status` 添加 `--session`，核对画稿所在实例。

```powershell
$cli = (Resolve-Path './scripts/client.py').Path
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$status = python -X utf8 $cli status | ConvertFrom-Json
if (!$status.ok) { throw $status.error.message }
$sid = $status.result.session
$docInfo = python -X utf8 $cli get_document --session $sid | ConvertFrom-Json
if (!$docInfo.ok) { throw $docInfo.error.message }
$docId = $docInfo.result.document
@{document=$docId} | ConvertTo-Json -Compress | python -X utf8 $cli list_layers --session $sid --file -
@{method='draw_strokes'} | ConvertTo-Json -Compress | python -X utf8 $cli describe --session $sid --file -
```

较长的参数可写为 UTF-8 JSON，再传 `--file <路径>`。每次读取返回值先检查 `ok`。连接报 `offline` 时检查 Krita 是否已运行、插件是否已启用并在启用后重启。

## 定位和编辑

- **文档与图层**。用 `list_documents` 按路径或名称确认画稿，再用 `list_layers` 按父组、堆叠顺序和预览辨认节点。后续调用传返回的 UUID。重开画稿后重新获取文档 ID。原生画笔和工具需要活动视图，可用 `activate_document` 激活。
- **结构**。用 `update_layer(parent=..., above=...)` 整理层级，`above` 指目标位置下方的同组图层。用 `transform_layer(operation="translate")` 移动画布上的内容。向下合并前核对紧邻的两个层 ID 和 `describe` 的合并条件，后续编辑使用返回的合并层 ID。
- **笔刷与像素**。用 `list_resources(type="brush")` 取得 `id`，供 `set_paint_state`、`draw_strokes` 和描边脚本使用。`fill_shape` 执行纯色填充。压力和笔画不透明度为 0–1，坐标用画布像素。外观用 `preview`，原层数据用 `read_region(source="pixels")`。将读取的 `fingerprint` 传给 `write_region.expected`。透明蒙版的灰度使用 `source="mask"`。局部写入可传编辑蒙版，省略时遵循当前选区。
- **描边**。轮廓随形状更新用原生 FX。需要指定笔刷质感时，用配套脚本在独立层描摹透明轮廓。先辨认现有描边，按最终显示尺寸核对粗细。[描边操作与示例](references/outlines.md)
- **原生工具与编辑**。吸色、填充、渐变和魔棒用 `apply_tool`。在透明蒙版上绘制时传蒙版 UUID。用独立滤镜或渐变填充层交付可继续编辑的效果。[原生工具和日常编辑](references/native-editing.md)
- **AI**。用户指定 Krita AI Diffusion 时，按指南生成、查看并采用候选。[局部重绘调用指南](references/ai-diffusion.md)

## 重试、撤回和交付

可能修改画稿、创建文件或提交作业的命令，预先生成请求 UUID（PowerShell 用 `[guid]::NewGuid().ToString()`），以 `--id` 传入。超时后用同一会话、同一 ID、同一方法和参数查询原请求。会话重启或目标已变化时重读实际状态。记录编辑返回的 `edit`，用 `undo_edit` 从该画稿最近一次插件编辑开始逐笔撤回。历史有容量上限，重启后失效。

查 `describe.categories` 按用途找命令，查单个方法的 `details.conditions` 确认条件参数。`changed=false` 表示没有新编辑，只将实际返回的 `edit` 记入撤回列表。每幅画稿最多 32 笔，共享历史预算可能使旧回执提前失效。遇到 `selection_out_of_bounds` 先调整目标范围。遇到 `geometry_uncertain` 先核对画布、预览和原生历史。遇到 `receipt_expired` 表示原请求已成功但详细结果已过期，先核对实际产物，避免重复执行。

用相同的 `rect`、`width` 做修改前后的 `preview` 或 `compare`。用已撤回的原回执调用 `redo_edit`。交付分层副本用 `save_copy`，保存当前画稿用 `save_document`，导出图片用 `export_png`。检查实际输出的文件。临时预览在会话正常关闭 7 天后可能被清理，交付文件使用明确路径。
