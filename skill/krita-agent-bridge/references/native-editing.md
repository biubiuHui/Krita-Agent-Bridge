# Krita 原生工具与日常编辑

先查 `describe`，再查 `list_documents`、`list_layers`。画稿编辑使用当前打开实例的文档 UUID 和准确的节点 UUID。坐标取画稿原始像素，截图中的缩放仅用于查看位置。原生工具和用户画笔状态需要当前活动视图。

- **吸色和铺色**。用 `apply_tool(tool="sample_color", point=[x,y], options={reference: ...})` 取颜色。默认采样可见合成图。取单层时显式传 `current_layer`，需要用户继续使用该颜色时传 `set_foreground=true`。油漆桶用 `tool="fill"` 和 `mode="contiguous"`，在目标底色层调用。线稿负责挡住颜色时用 `reference="all_visible"`，用 `grow_px` 处理抗锯齿白边。已有选区时用 `mode="selection"`，省略种子点。取模板颜色和调整用户工具栏设置分别用 `get_paint_state`、`set_paint_state`。
- **渐变和蒙版**。用 `list_resources(type="gradient")` 确认预设。若 `get_paint_state` 的渐变为空，先用 `set_paint_state(gradient=...)` 选中预设。用 `apply_tool(tool="gradient", start=[x1,y1], end=[x2,y2])` 拖渐变。需要遮挡或淡出时，用 `create_layer(type="transparencymask", parent=..., initial="white")`，将新蒙版 UUID 交给画笔或渐变工具。白色显示，黑色隐藏，灰色部分显示。检查精确灰度时调用 `read_region(source="mask")`。需要原生参数可调的背景渐变时，建 `type="filllayer", generator="gradient"`，用 `get_layer` 读实际配置，随后可通过 `update_layer(config=...)` 修改。
- **选区与局部编辑**。用 `apply_tool(tool="contiguous_select")` 选连通区，用 `set_selection` 从几何、Alpha 或文件构造选区并组合、扩缩、羽化。用 `get_selection(include_mask=true)` 读取软边。复制为新层用 `edit_selection_content(operation="copy_to_new_layer")`。普通复制和剪切会写入 Krita 剪贴板。粘贴可提供画稿坐标与新层／现有层目标。整层变换用 `transform_layer(scope="layer")`，移动或旋转选中像素用 `scope="selection_pixels"`。
- **调色**。用 `apply_adjustment` 调 HSV、色阶或曲线。需要保留可改参数时，用 `create_layer` 建 `filtermask`（作用于父层）或 `filterlayer`（作用于组内下方合成）。曲线的 `config` 采用 `{"channels":{"red":[[0,0],[1,0.5]]}}` 的形式。用 `get_layer` 读回配置，可将配置传给 `update_layer`，也可以只更新指定通道。局部调色用 `scope="selection"` 或以选区初始化可编辑滤镜，再核对合成结果。
- **尺寸与历史**。用 `resize_document` 区分画布边界、裁切和整图重采样。重采样后可用 `get_document.dpi` 核对横纵分辨率。仅需要另一种输出尺寸时用 `export_png(width=...)`。按文档保存返回的 `edit`，逆序撤回，再用同一 ID 顺序重做。保存回原文件前读取 `get_document(include_file_revision=true)`，可把路径和文件版本分别传入 `expected_path`、`expected_file_revision`。

原生工具、画笔、画布调整或选区操作产生结果后，读取实际图层、选区或文件核验。需要把参考线稿作为油漆桶边界时，同时核对线稿未被修改、底色层实际有像素。对可编辑效果用 KRA 保存并检查图层类型及配置。
