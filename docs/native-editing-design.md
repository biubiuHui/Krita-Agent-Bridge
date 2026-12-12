# Krita Agent Bridge 通用绘画与编辑开发设计

本文记录 Krita Agent Bridge 的编辑接口与验收规格。通信协议为 1，参考环境为 Krita 5.3.4。运行时可用字段、默认值和目标限制以 `describe` 和[接口目录](api-reference.md)为准。

变更与限制见[更新日志](../CHANGELOG.md)。回归时需覆盖选区移动的完整与部分越界、丢失原生历史缩略图、跨文档历史容量、重复写入保留重做、滤镜与填充节点手绘冲突、2400 万像素画布的局部几何填充和软蒙版逐字节一致性。

用户应当能够在一幅分层静态画稿中采色、铺底色、制作选区、遮挡、画渐变、复制和变换局部、调整构图与色彩、撤回与重做，并保存可继续编辑的 KRA。插件对外提供画稿坐标和文档对象，Skill 用这些操作组合具体画法。

## 1. 功能与原生实现的对应关系

| 用户操作 | 调用入口 | Krita 中实际执行的操作 |
|---|---|---|
| 从单层或可见合成图吸色 | 新增 `apply_tool` | 吸管点击画布，读取取样结果 |
| 在目标层铺色，以线稿作为边界 | `apply_tool` | 油漆桶按连通区域填充，可参考可见图层 |
| 填满已有选区 | `apply_tool` | 原生填充工具的当前选区模式 |
| 在绘画层或蒙版上拖渐变 | `apply_tool` | 原生渐变工具按起终点拖动 |
| 从色块建立选区 | `apply_tool` | 魔棒在种子点执行连通选区操作 |
| 查找笔刷或渐变、读取或设置绘画状态 | 新增 `list_resources`、`get_paint_state`、`set_paint_state` | 本机资源库和活动 `View` |
| 检查单个节点、画原画或蒙版 | 新增 `get_layer`，扩展 `draw_strokes`、`fill_shape`、`read_region`、`write_region` | 节点属性、原生笔刷和形状操作、蒙版灰度数据 |
| 建透明蒙版、渐变填充层、滤镜层或滤镜蒙版 | 扩展 `create_layer`、`update_layer`、`delete_layer` | 创建对应原生节点，保留可编辑的图层结构 |
| 从轮廓建立选区、加减选区和修整边缘 | 扩展 `set_selection`，复用 `get_selection` | 原生选区、选区工具与 `Selection` 运算 |
| 复制、剪切、粘贴、清除选中内容、复制到新层 | 新增 `edit_selection_content` | Krita 剪贴板、原生选区覆盖率和独立绘画层 |
| 移动、缩放、旋转或翻转物品、图组或局部像素 | `transform_layer` | 原生节点变换或原生自由变换 |
| 裁切、改变画布边界、整图重采样 | 新增 `resize_document` | `Document.crop`、`resizeImage`、`scaleImage` |
| 调色相／饱和度、色阶或曲线 | 新增 `apply_adjustment`，可编辑效果走上述建层接口 | Krita 滤镜、滤镜层和滤镜蒙版 |
| 撤回、重做、保存当前文档 | 扩展 `undo_edit`，新增 `redo_edit`、`save_document` | 文档级编辑历史和原生文档保存 |

工具选项通过同一方法的参数区分。建立透明蒙版后可绘制黑色隐藏对象的局部，也可拖渐变使远景逐渐淡出。

## 2. 公共调用约定

- 延用现有请求结构、`--session`、请求 UUID 和 JSON 回执。文档编辑显式传 `document`，节点通过该文档 `list_layers` 返回的 `layer` UUID 定位，蒙版也使用自己的节点 UUID。相同请求 ID 的超时重试复用已有回执。[客户端实现](../krita_agent_bridge/client.py)
- 点用画稿像素坐标 `[x,y]`，左上为原点，矩形用 `[x,y,width,height]`。原生工具执行时从指定文档的活动视图转换坐标，处理缩放、平移、视图镜像、旋转和高 DPI。屏幕坐标留在插件内部。需要切换画稿时复用 `activate_document`。目标在画布内但超出可见视口时，可临时调整视图后还原。无法可靠投递整条手势时在落笔前返回错误。
- 写入对象与取样／参考对象分别建模。`layer` 是执行工具的节点，`reference=current_layer|all_visible` 指定吸色或连通判断的依据。所有可见层里可能还有前景物，Skill 需根据图层树选取合适的参考范围。
- 区分临时工具选项与用户持久状态。单次调用在主线程串行设置目标、工具及参数，执行后等待 Krita 完成，读回结果，并在成功或失败后恢复临时改动的活动层、工具和选项。显式的 `set_paint_state`、吸管的 `set_foreground=true` 及产生的画稿／选区结果应保留。按语义确定的默认值执行，避免继承上次使用油漆桶的容差或参考方式。
- 读取和视图状态变更不占画稿历史。可撤回的画稿操作实际产生变化时返回 `edit`、`document`、受影响节点及适用的 `bounds`。
- `describe(method=...)` 的 `details.variant_parameters` 列出选择变体的字段及各变体的参数。`?` 表示可选。发现与校验共用同一套定义。未知字段、跨文档 UUID、锁定目标、无效资源和不可用工具应在写入前返回可区分的错误。

## 3. 工具、资源与颜色

### 工具契约

`apply_tool(document, layer, tool, options, ...)` 的几何参数按下表放在顶层。所有选择操作只改变指定文档的选区。工具遵循当前有效选区及节点锁定规则。

| `tool` | 几何与 `options` | 成功结果 |
|---|---|---|
| `sample_color` | 传 `point`，可设置 `reference`、`radius_px`、`set_foreground`。默认可见合成、单像素取样、只返回颜色。映射原生半径时应以单像素样本校验。 | 取样颜色及色彩空间、sRGB 显示值。显式要求时更新前景色。若工具没有取得颜色，应报告空结果，避免返回上次的前景色。 |
| `fill` | `options.mode=contiguous` 时需要 `point`，可设 `reference`、`threshold`、`grow_px` 和 `antialias`。默认目标层参考、零扩张。填充色可用 `foreground`、`background` 或十六进制颜色。 | 写入目标绘画层或适用的灰度蒙版。返回变动区域。 |
| `fill` | `options.mode=selection` 使用已有选区和指定颜色，省略种子点。该模式若无选区应报告空选区，防止意外铺满整幅画。全画布铺色可显式全选后调用。 | 填充选区，保留软边覆盖率。 |
| `gradient` | 传 `start` 与 `end`，`options.gradient` 取当前预设或资源 ID。`shape` 接受 `linear`、`radial`，默认线性、正向。可用 `reverse` 反向或指定前景与背景色供预设使用。起终点必须有距离。 | 在绘画层生成像素渐变，在透明蒙版上生成可见度渐变。 |
| `contiguous_select` | 传 `point`，可设置 `reference`、`threshold`、`combine`。组合方式为替换、加、减、交，默认替换。 | 返回选区边界与编辑回执。灰度覆盖可用 `get_selection` 读取。 |

`threshold` 对外使用 0–1 标度，与当前 Krita 工具的本机刻度作明确映射。两项连通工具各自在 `describe` 公布经过样图标定的默认值。参考合成图进行油漆桶填充时，只向显式指定的目标层落色。[填充工具](https://docs.krita.org/en/reference_manual/tools/fill.html) · [吸管](https://docs.krita.org/en/reference_manual/tools/color_sampler.html) · [渐变工具](https://docs.krita.org/en/reference_manual/tools/gradient_draw.html)

### 资源与视图状态

- `list_resources(type, search?)` 支持 `brush`、`gradient`，返回每条资源的 `id`、`name`、`filename`。用 `id` 读取或设置绘画状态、绘画和选择渐变预设。
- `get_paint_state(document)` 返回活动视图的 `foreground`、`background`、`brush`、`size`（px）、`opacity`（0–1）、`eraser` 和 `gradient`。`set_paint_state(document, ...fields)` 只修改传入字段，回读实际值。颜色输入至少接受 sRGB `#RRGGBB`。原生采样色保留可还原的颜色空间与分量，以供再次绘制。
- `draw_strokes` 和 `fill_shape` 保留原有十六进制颜色输入，同时允许引用当前前景色或背景色。用户要交接给手工绘制时才需要持久设置画笔或颜色。[原有绘画上下文](../krita_agent_bridge/canvas_paint.py)

## 4. 图层、蒙版、渐变与调色

`get_layer(document, layer)` 返回节点类型、父节点、堆叠位置、边界、锁定和动画状态。对下表的特殊节点附加对应配置。沿用 Krita 图层树中的类型名。渐变生成器的类型与配置分开，`type="filllayer", generator="gradient"` 可以直接表达一个可编辑渐变层。

| 节点 | 创建与修改契约 |
|---|---|
| 透明蒙版 `transparencymask` | `create_layer` 传被遮罩层或组的 `parent`，`initial=white\|black\|selection`，默认全白。选区初始化复制当时的灰度覆盖。黑隐藏、白显示、灰色部分显示。通过蒙版 UUID 画笔绘制、拖渐变、读写灰度、改名、开关或移除。移除可单独撤回，恢复原节点标识、内容、位置与显隐。 |
| 渐变填充层 `filllayer` | `generator="gradient"`，`config` 含起点、终点、形状、反向，以及一组色标或一个可解析预设。色标含位置 0–1、颜色和透明度。明确保存画布坐标单位与色标值。在 `get_layer` 回读配置，`update_layer(config=...)` 局部更新，同一图层继续可编辑。 |
| 滤镜层 `filterlayer` | 在指定父组和堆叠位置创建，使用原生滤镜影响下方合成结果。参数用下面的 `adjustment` 与 `config`，可用当前选区初始化作用范围。打开 KRA 后仍可在图层属性中修改。 |
| 滤镜蒙版 `filtermask` | 明确指定被调整的父层，可用全范围或当前软选区初始化。调色只作用于父层。更新配置、显隐和删除均可按节点 UUID 操作。 |

带子蒙版的静态绘画层与蒙版本身都应可定位。编辑父层时检查其原像素，编辑蒙版时检查单通道覆盖值。`read_region(source="mask", layer=蒙版ID)` 和 `write_region(source="mask", ...)` 使用同尺寸、不带透明度的 8 位灰度 PNG。分别支持回读指纹与 `expected` 冲突保护。`source` 指定目标数据，可选的 `mask` 参数限制写入范围。`read_region` 支持 `pixels`、`mask`、`projection`，`write_region` 只接受 `pixels` 或 `mask`。[透明蒙版手册](https://docs.krita.org/en/reference_manual/layers_and_masks/transparency_masks.html) · [渐变填充层手册](https://docs.krita.org/en/reference_manual/layers_and_masks/fill_layer_generators/gradient.html)

### 共用的调色参数

`apply_adjustment(document, layer, adjustment, config, scope)` 将结果写到静态绘画层，`scope=layer|selection`。滤镜层和滤镜蒙版使用同一份参数描述，方便把已验证的调色配置交给后续 Agent。

| `adjustment` | 配置约定与适配要求 |
|---|---|
| `hsv` | `hue_deg` 为 −180 到 180 度，`saturation`、`value` 为 −1 到 1 的相对调整量，默认均为 0。适配时明确选用 HSV，测试色块以区分明度 V 和 HSL 的亮度 L。 |
| `levels` | `input_black`、`input_white`、`gamma`、`output_black`、`output_white`，默认分别为 0、1、1、0、1。黑白点统一为 0–1，输入黑点小于白点，gamma 为正数。 |
| `curves` | `config.channels` 的键可为 `composite`、`red`、`green` 或 `blue`，值为按输入位置递增的 `[input, output]` 点列，两个分量均为 0–1。更新只改指定通道。`get_layer` 返回可直接传给 `update_layer` 的配置。 |

对照目标版本自带滤镜核验参数名、单位和色彩模型，在插件内部映射稳定的参数。对选区调色以软覆盖率混合，含透明边缘的测试图需核对 Alpha。可编辑节点用 `Document.createFilterLayer/createFilterMask` 等接口。直接调色可用原生滤镜，并验证真正修改的区域。[调色滤镜](https://docs.krita.org/en/reference_manual/filters/adjust.html) · [滤镜蒙版](https://docs.krita.org/en/reference_manual/layers_and_masks/filter_masks.html)

## 5. 选区、剪贴和变换

### 选区与选中像素

- `set_selection(document, type, ...)` 支持 `rect|file|clear|all|layer_alpha|ellipse|polygon`。椭圆取矩形，多边形取画稿坐标点列，图层透明度取显式源层的原像素 Alpha。用 `combine=replace|add|subtract|intersect` 组合。修改现有选区使用 `type="modify", operation=invert|grow|shrink|feather`，距离或半径以像素计。反选默认作用域为画布。移动选区边界与移动选中像素的入口应有明确区别。
- `edit_selection_content(document, layer, operation, ...)` 的 `copy|cut|clear|copy_to_new_layer` 要求非空选区。复制和剪切使用 Krita 剪贴板，返回来源边界。剪切同时清除选中的原像素，清除只修改图层。`copy_to_new_layer` 在源层的同组上方创建静态绘画层、按原画布位置放置结果，回传新层 UUID，保留源像素和用户剪贴板。
- `operation=paste` 接受 Krita 当前剪贴板，`destination=new_layer|current_layer`，可指定左上角 `point`。来源为本插件复制且剪贴板仍匹配时，默认沿用原位置，其他来源省略坐标时使用 Krita 原生粘贴位置并回传边界。有无目标选区都可粘贴。剪贴阶段已经应用的软边不能因内部重用同一选区而被无意乘两次。粘贴入现有层若需额外裁切，由显式 `clip_to_selection` 决定，默认关闭。
- 编辑回执保护画稿。剪贴板变化单独说明。纯复制没有画稿 `edit`。撤回剪切恢复源像素。重做粘贴从首次粘贴内容恢复，即使用户随后又复制了别的东西。多步的“复制到新层”作为一笔编辑撤回。Krita 的 `Selection.paste` 会使用接收方的选区，适配时要验证软边与目标位置。[Selection API](https://api.kde.org/legacy/krita/html/classSelection.html) · [对应版本剪贴实现](https://github.com/KDE/krita/blob/c5b23e3/libs/libkis/Selection.cpp)

### 数值变换

`transform_layer(document, layer, scope, operation, ...)`。每次使用一个明确的操作，位移用 `dx,dy`，缩放用正数 `scale_x,scale_y`，旋转用顺时针 `angle_deg`，翻转用 `flip_horizontal|flip_vertical`。中心 `pivot=[x,y]` 使用画稿坐标，省略时采用目标内容或选区边界中心。缩放和旋转可传经过验证的 `resample`，至少覆盖像素画所需的最近邻和插画所需的平滑重采样。

- `scope=layer` 对完整物品生效，覆盖静态绘画层、带透明蒙版的绘画层及由支持节点组成的组。父子节点按同一变换对齐，坐标只应用一次。保留层级、标识、可见性和可编辑 FX，变换前检查整个受影响子树。
- `scope=selection_pixels` 对目标静态绘画层中被选中的内容生效。按软选区提取、清出原位置、变换并合回同层。选区随变换后的选中内容移动。处理源与目标区域重叠，保留其他图层及影响范围外的像素。结果返回变换前后边界。无子蒙版的静态绘画层做整像素平移时直接移动原生节点。
- 核验原生节点变换及自由变换对蒙版、组、旋转中心和边界的实际行为。仅移动、旋转末端节点会导致柜台、商人和遮挡错位，不能据此通过整组变换验收。[Krita 变形工具](https://docs.krita.org/en/reference_manual/tools/transform.html)

## 6. 画布、历史与保存

| 接口 | 契约及结果 |
|---|---|
| `resize_document(document, mode="canvas", rect)` | 在旧画布坐标系给出新边界，矩形起点可为负数以在左、上侧留白。调用原生画布尺寸操作，保留内容的像素比例。返回新尺寸和旧内容在新坐标系中的偏移。 |
| `resize_document(document, mode="crop", rect)` | 按绘图区域裁切分层文档，沿用 Krita 原生裁切的边界行为。返回新尺寸。测试扩大画布后能否找回界外像素，以此记录 `canvas` 与 `crop` 的实际差异。 |
| `resize_document(document, mode="resample", width, height, resample)` | 用指定插值重采样整张分层画稿。核对像素尺寸及分辨率，保留原文档的分辨率设置。仅需改变成品 PNG 尺寸时继续用 `export_png(width=...)`。 |
| `undo_edit(document, edit)` / `redo_edit(document, edit)` | 对同一文档的最新可撤回编辑或下一笔可重做编辑执行操作。两者使用同一个编辑 ID。按 A、B 修改后可依次撤回 B、A，再重做 A、B。撤回后出现新分支，旧分支的重做应明确失效。 |
| `save_document(document, expected_path?, expected_file_revision?, path?)` | 已命名文档通过原生 `Document.save()` 保存回当前文件。`expected_path` 可校验调用方认定的目标。未命名文档可通过 `path` 首次保存并绑定新的 KRA 路径。支持格式和可能的扁平化影响通过发现接口公布。存在多个图层而原格式无法保存它们时，返回具体原因并给出分层副本入口。成功回读实际路径与修改标志。 |

保存文件不进入画稿撤回栈。`save_copy` 继续写新路径并保留文档原路径，`export_png` 继续输出渲染结果。扩展 `get_document`，可选 `include_file_revision=true` 回传当前文件版本标记。`save_document` 可用 `expected_file_revision` 校验磁盘文件在观察后是否被外部替换。文件占用、磁盘冲突或写入失败后保持画稿可继续编辑。首次保存不得覆盖已有同名文件，已有文件原位保存交给 Krita 的文档保存机制。[文档 API 实现](https://github.com/KDE/krita/blob/c5b23e3/libs/libkis/Document.cpp)

### 实现编辑历史的关键约束

1. `Canvas._history` 保存前后状态的恢复依据，按文档维护撤回和重做顺序，并限制记录容量。原生 FX 还校验 Krita 历史中的具体命令。[编辑历史](../krita_agent_bridge/canvas.py) · [FX 原生历史](../krita_agent_bridge/style_undo.py)
2. 对原生工具、变换、裁切、可编辑滤镜及填充层，优先绑定实际文档的原生命令。对像素快照类编辑保留前后数据与指纹。一次插件请求可能产生多个原生命令，应对外形成一个逻辑回执。撤回和重做都应先校验文档、目标、预期状态和可用历史，避免误撤用户手动操作。
3. 画笔、结构、选区、像素、FX 和 AI 候选回写共用同一历史契约。重做笔刷或 AI 结果时恢复已产生的结果。容量淘汰、文件关闭重开及会话重启后，过期回执返回明确错误。
4. 在分配大面积快照、裁切、跨层变换或创建子节点之前检查可恢复性。失败时回滚已发生的部分，并恢复视图状态。缩放整图等大操作要验证文档级历史在目标版本中的行为，不能把仅能恢复合成图的快照当作分层恢复。

## 7. 调用示例

下列对象可作为客户端的 `--file` 参数内容。示例名称为设计接口，尖括号中的值由当前会话返回。

**在独立底色层填充，使用可见线稿作为边界。** 调用 `apply_tool`。

```json
{
  "document": "<document>",
  "layer": "<flats-layer>",
  "tool": "fill",
  "point": [120, 84],
  "options": {"mode": "contiguous", "reference": "all_visible", "color": "#B87946", "threshold": 0.12, "grow_px": 1, "antialias": true}
}
```

**让远景由可见过渡至隐藏。** 调用 `create_layer`，取回蒙版 UUID 后调用 `apply_tool`。预设取自 `list_resources`，选择“前景到背景”。示例使用白到黑，方向由起终点决定。

```json
{"document":"<document>","name":"远景可见范围","type":"transparencymask","parent":"<scenery-layer>","initial":"white"}
```

```json
{
  "document": "<document>",
  "layer": "<returned-mask>",
  "tool": "gradient",
  "start": [100, 160],
  "end": [100, 40],
  "options": {"gradient":"<foreground-to-background-resource>","shape":"linear","foreground":"#FFFFFF","background":"#000000","reverse":false}
}
```

**选中一只耳朵，复制出来并单独旋转。** `set_selection(type="polygon", points=...)` → `edit_selection_content(operation="copy_to_new_layer", name="耳朵")` → `transform_layer(layer=返回的新层UUID, scope="layer", operation="rotate", angle_deg=8, pivot=...)`。检查选区轮廓、复制层位置和画稿坐标中的旋转中心。

## 8. 代码落点与 Skill 交付

- [接口目录](../krita_agent_bridge/catalog.py) 维护兼容参数与能力发现。[文档模块](../krita_agent_bridge/documents.py) 负责会话定位、尺寸及保存。[绘画模块](../krita_agent_bridge/canvas_paint.py) 复用现有原生笔刷和视图状态恢复逻辑，为原生工具按需增加适配。节点结构和蒙版扩展落在 [Canvas](../krita_agent_bridge/canvas.py)、[图层操作](../krita_agent_bridge/layer_ops.py) 与 [区域读写](../krita_agent_bridge/canvas_regions.py)。工具的鼠标输入及工具选项控件定位应集中在原生工具适配代码中。
- 原生工具通过工厂 ID 找到按钮及选项。对 Krita 5.3.4 无对象名称的控件核对按钮组和数值控件结构。原生自由变换使用临时变形蒙版渲染指定的矩阵，再将结果提交到原节点。使用 [原生编辑回归](../tests/krita_editing.py) 核对图层、画布、剪贴、调色与混合历史。
- 更新[通用 Skill](../skill/krita-agent-bridge/SKILL.md)，保留“连接、发现、选文档与节点、操作、预览”的主流程。新增针对工具状态、蒙版、局部编辑、调整与保存的按需引用。示例使用当前会话的资源和 UUID。Skill 应能分清取显示色与原色、蒙版节点与单次写入蒙版、选区边界与选中内容、像素渐变与可编辑填充层、数据保存与 PNG 导出。
- 发布时同步插件目录、手册、Skill 和构建出的两份 ZIP，按 [构建脚本](../build.py) 校验归档与源码一致。开发设计本身不表示插件已升级。

## 9. 验收矩阵

在独立 Krita 进程中使用合成的临时画稿，从构建出的插件和 Skill ZIP 执行真实调用。像素操作核对像素，图层操作核对 UUID、层级和原生属性，文件操作重开输出文件核对。[原生回归](../tests/native_smoke.py)

| 场景 | 通过条件 |
|---|---|
| 资源、视图与工具输入 | 从本机列表选笔刷与渐变。在缩放、平移、镜像或旋转视图及两个文档间核对落点。成功、失败后临时工具状态均恢复。显式保存的前景色在 Krita 面板可见。 |
| 吸管、油漆桶与魔棒 | 上下两层放不同颜色。当前层与合成取样各得预期颜色。底色层用可见线稿作参考，只填封闭部分，线稿像素一致。检查有孔、相邻、抗锯齿和容差边界。魔棒加选、减选后读取蒙版核对 0–255 覆盖。 |
| 透明蒙版与两种渐变 | 白、黑、来自选区的初始化均正确。在蒙版上画、擦、填、拖渐变和灰度读写，确认父层原像素相同。能切回父层修画。可编辑渐变填充层重开 KRA 后可在原生面板修改色标和方向，PNG 呈现相应合成。 |
| 选区、剪贴与局部变换 | 用套索选中含孔洞与软边的对象。复制到新层位置正确，源像素保留。剪切、清除、粘贴、旋转和局部移动覆盖重叠区域。逆序撤回后软边和原布局恢复。换剪贴板后重做粘贴仍是原内容。 |
| 整层和图组变换 | 带透明蒙版、子层、描边的对象执行平移、缩放、旋转、双向翻转。检查蒙版与对象的相对位置、枢轴和重采样。棋盘像素图验证最近邻，组内 UUID 与顺序可复查。 |
| 三种尺寸操作 | 留白保留原像素大小。裁切符合边界及原点约定。重采样达到目标像素尺寸。对同一画稿仅缩放导出 PNG 时，文档尺寸和修改状态保持原值。 |
| 三种调色与两种可编辑节点 | 彩条、灰阶和透明边缘覆盖 HSV、色阶、曲线。中性设置与原图一致，软选区外不受影响。滤镜层影响下方，滤镜蒙版只影响父层。保存重开 KRA 后可回读、修改滤镜并观察画面变化。 |
| 历史与故障恢复 | 混合原生工具、结构、像素快照、FX 和 AI 回写，执行多级撤回和重做。确认重做后结果一致。核对手动插入编辑、同名文档切换、历史淘汰、超时重试和部分写入失败时的目标与结果。 |
| 保存与兼容交付 | 未命名画稿首次保存到新 KRA，已有 KRA 原位保存并重开。验证旧路径保护、外部替换、写入失败和修改标志。原版客户端与 Skill 的基础命令继续工作，新 Skill 依据 `describe` 选择受支持的操作。 |
