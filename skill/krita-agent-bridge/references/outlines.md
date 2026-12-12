# 统一图层描边

先从 `list_layers` 确认对象、父组、可见性和独立线稿层。用相同矩形比较 `read_region(source="pixels")` 与 `preview`。像素中已经画进颜色的深边会与新描边叠加。有独立线稿时可在副本上隐藏旧线检查；轮廓与填色合在同层时，先取得干净的填色轮廓，或只修改现有线稿。整幅不透明场景的透明轮廓只能描出画布边框。轮廓内部的结构线需要单独的线稿或明确的绘制路径。

## 在 Fx 面板里可编辑的纯色描边

1. 用 `describe` 确认有 `get_layer_style`、`update_layer_style`。将目标文档显示在活动视图中，读取 `get_layer_style`，传入目标 `document` 和 `layer`。返回值包括 `has_style`、FX 总开关 `enabled`、`stroke`、其他可见效果的原生标识 `other_effects` 和 `fingerprint`。没有可读描边时 `stroke` 为 `null`。已启用的投影标识为 `DrSh`。
2. 只传需要改的字段。传目标图层自己的 `expected` 指纹。发生冲突时重新读取、核对用户当前设置。只改宽度可传下面的对象作为 `update_layer_style` 参数，替换三个占位值和示例宽度。

   ```json
   {
     "document": "<document>",
     "layer": "<layer>",
     "expected": "<target fingerprint>",
     "stroke": {"width": 3}
   }
   ```

3. 统一多个对象时，从已确认的参考层读取 `stroke`。纯色填充 `fill=solid` 可复制 `color`（`#RRGGBB`）、`width`（0–250 整数画布像素）、`position`（`inside`、`center`、`outside`）、`opacity`（0–1，原生精度 1%）和 `blend_mode`（如 `normal`、`multiply`）。`fill` 是只读字段。逐层取得目标指纹后提交。参考层与目标在游戏中的缩放比例不同时，按最终显示尺寸调整像素宽度。
4. `stroke.enabled` 控制单个描边。顶层 `enabled` 控制全部 FX，重新开启它可能同时显示投影。需要在保存和重开后继续保留整套参数，可保留各单项勾选并关 FX 总开关。Krita 导出的样式数据会省略未勾选的单项效果。通过插件关闭的描边，在同一会话、对应原生历史项仍为当前项时可读取上次参数。修改带其他已取消勾选效果的样式时，它们的隐藏参数可能丢失。嵌入图案的样式可读取，插件会拒绝无法保证保真的修改。
5. 取回 `edit`，检查 `preview` 的对象边缘和原有其他效果。相同参数返回 `changed=false`，无需撤回。将回执交给目标文档的 `undo_edit` 可撤回当前原生 FX 历史项。若之后有手工编辑，先保留用户的改动，并报告历史冲突。保存可编辑效果用 `save_copy` 导出 KRA。`export_png`、`preview` 和 `read_region(source="projection")` 会渲染效果，`pixels` 仍返回原层。向外描边时给导出矩形预留余量，特别是精灵图集。

## 用同一款原生笔刷沿轮廓绘制

运行脚本的 Python 需要 Pillow。先激活文档，用 `list_resources(type="brush")` 取得资源 `id`，再确定颜色、大小和不透明度。源对象须是没有子蒙版的静态标准 sRGB RGBA/U8 绘画层，轮廓在画布内。脚本会在选区可能裁断笔画时停止。

从 Skill 根目录运行。下列变量由调用方从本次连接、目标层和项目美术规范取得。

```powershell
python -X utf8 scripts/brush_outline.py --session $sid --document $docId --source $sourceId --new-layer $outlineName --brush $brushId --size $widthPx --color $lineColor
```

脚本沿源层透明度提取闭合轮廓，以满压力调用 Krita 的 `draw_strokes`，支持孔洞和彼此分开的形状。`--threshold` 默认为 128，可传 1–255 选择轮廓所经过的透明度。`--opacity` 使用 0–1 标度，允许值大于 0。查看结果时核对洞边、拐角、画布边缘和笔刷纹理。

源轮廓改形后，传 `--replace-layer $oldOutlineId` 取代 `--new-layer`。脚本把新线稿放在指定旧线稿上方，成功后隐藏旧层，保留其像素和原层级。结果中的 `layer` 是新线稿 UUID。保存 `edits`，按逆序交给 `undo_edit` 可还原。请求中断且返回 `journal` 时，用同一脚本的 `--resume <journal路径>` 在原会话续做，可沿用原请求编号。
