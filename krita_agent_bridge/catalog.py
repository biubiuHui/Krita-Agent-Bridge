"""Operation discovery for the local JSON client."""
import os

D = "<document UUID>"
L = "<layer UUID>"
ART = "C:/Art" if os.name == "nt" else "/art"
MAX_PIXELS = 20_000_000
VIEW = "document?, layer?, rect?, width?, path?"
BLEND_MODES = ("normal", "multiply", "screen", "overlay", "darken", "lighten", "addition", "subtract", "difference")

CATEGORIES = {
    "session": ["status", "describe"],
    "documents": ["list_documents", "get_document", "create_document", "open_document", "activate_document",
                  "resize_document"],
    "layers": ["list_layers", "get_layer", "create_layer", "update_layer", "set_active_layer",
               "duplicate_layer", "delete_layer", "merge_down", "transform_layer"],
    "painting": ["list_resources", "get_paint_state", "set_paint_state", "draw_strokes", "fill_shape", "apply_tool"],
    "selection": ["get_selection", "set_selection", "edit_selection_content"],
    "effects": ["get_layer_style", "update_layer_style", "apply_adjustment"],
    "pixels": ["read_region", "write_region"],
    "files": ["preview", "compare", "save_document", "save_copy", "export_png"],
    "history": ["undo_edit", "redo_edit"],
    "ai_diffusion": ["ai_status", "refine", "job_status", "cancel_job", "apply_result"],
}

VARIANTS = {
    "apply_tool": ("tool", None, {"sample_color": "point", "fill": "point?",
                                  "gradient": "start, end", "contiguous_select": "point"}),
    "create_layer": ("type", "paintlayer", {
        "paintlayer": "parent?", "grouplayer": "parent?", "transparencymask": "parent, initial?",
        "filllayer": "parent?, initial?, generator?, config?",
        "filterlayer": "parent?, initial?, adjustment, config?",
        "filtermask": "parent, initial?, adjustment, config?",
    }),
    "set_selection": ("type", None, {
        "rect": "rect, combine?", "file": "rect, path, combine?", "clear": "", "all": "combine?",
        "layer_alpha": "layer, combine?", "ellipse": "rect, combine?", "polygon": "points, combine?",
        "modify": "operation, radius_px?",
    }),
    "fill_shape": ("shape", None, {"rectangle": "rect", "ellipse": "rect", "polygon": "points"}),
    "transform_layer": ("operation", None, {
        "translate": "dx, dy", "scale": "scale_x, scale_y?, pivot?", "rotate": "angle_deg, pivot?",
        "flip_horizontal": "pivot?", "flip_vertical": "pivot?",
    }),
    "edit_selection_content": ("operation", None, {
        "copy": "", "cut": "", "clear": "", "copy_to_new_layer": "name?",
        "paste": "name?, point?, destination?, clip_to_selection?",
    }),
    "resize_document": ("mode", None, {"canvas": "rect", "crop": "rect",
                                         "resample": "width, height, resample?"}),
}

# Conditions refine the fields permitted by OPS and VARIANTS. A list of
# values in "when" matches any one of them. Expose the same rules to clients.
FILL_MODES = ["contiguous", "selection"]
RADIUS_OPERATIONS = ["grow", "shrink", "feather"]
CONDITIONS = {
    "apply_tool": [
        {"when": {"tool": "fill", "options.mode": "contiguous"}, "required": ["point"]},
        {"when": {"tool": "fill", "options.mode": "selection"}, "forbidden": ["point"]},
    ],
    "set_selection": [
        {"when": {"operation": RADIUS_OPERATIONS}, "required": ["radius_px"]},
        {"when": {"operation": "invert"}, "forbidden": ["radius_px"]},
    ],
    "update_layer": [{"if_present": "config", "only": ["document", "layer", "config"]}],
    "read_region": [{"when": {"source": ["pixels", "mask"]}, "required": ["layer"]}],
    "write_region": [{"when": {"source": "mask"}, "forbidden": ["alpha"]}],
    "edit_selection_content": [{"when": {"destination": "current_layer"}, "forbidden": ["name"]}],
    "apply_result": [{"when": {"target": "layer"}, "forbidden": ["name"]}],
}

PAINT_STATE = {"active_view": True, "size_px": [0.01, 1000], "opacity": [0, 1]}
REGION = {"coordinates": "canvas_px", "max_pixels": MAX_PIXELS,
          "pixels_format": "static standard sRGB RGBA/U8 paintlayer",
          "mask_format": "8-bit opaque grayscale PNG", "mask_target": "transparencymask"}

DETAILS = {
    "status": {"include_styles": {"default": True, "type": "boolean"}},
    "get_paint_state": {"active_view": True, "size_unit": "px", "opacity": [0, 1]},
    "set_paint_state": PAINT_STATE,
    "draw_strokes": {**PAINT_STATE, "coordinates": "canvas_px", "pressure": [0, 1], "max_points": 8192,
                     "max_snapshot_pixels": MAX_PIXELS, "snapshot": "canvas and layer bounds"},
    "fill_shape": {"active_view": True, "coordinates": "canvas_px", "opacity": [0, 1], "polygon_points": [3, 8192],
                   "max_snapshot_pixels": MAX_PIXELS, "snapshot": "local solid fill unless wrapping or editing masks"},
    "update_layer": {"opacity": [0, 255], "blending_mode": list(BLEND_MODES)},
    "update_layer_style": {"active_view": True, "stroke": {"width_px": [0, 250], "opacity": [0, 1]}},
    "save_document": {"existing_formats": [".kra", ".ora"], "first_save": "path to a new .kra",
                      "ora": "paint and group layers without layer styles only"},
    "apply_tool": {"active_view": True, "coordinates": "canvas_px", "variants": {
        "sample_color": {"geometry": ["point"], "options": {
            "reference": ["all_visible", "current_layer"], "radius_px": {"min": 1, "max": 100, "default": 1},
            "set_foreground": {"default": False}}},
        "fill": {"targets": ["paintlayer", "transparencymask"], "default_mode": FILL_MODES[0], "options": {
            "mode": FILL_MODES, "reference": ["current_layer", "all_visible"],
            "threshold": {"min": 0, "max": 1, "default": .08},
            "grow_px": {"min": -400, "max": 400, "default": 0}, "antialias": {"default": True},
            "color": ["foreground", "background", "#RRGGBB"]}, "point_required_in": "contiguous"},
        "gradient": {"geometry": ["start", "end"], "targets": ["paintlayer", "transparencymask"],
                     "options": {"gradient": "current or resource identifier", "shape": ["linear", "radial"],
                                 "reverse": {"default": False}, "foreground": "#RRGGBB",
                                 "background": "#RRGGBB"}},
        "contiguous_select": {"geometry": ["point"], "options": {
            "reference": ["current_layer", "all_visible"], "threshold": {"min": 0, "max": 1, "default": .08},
            "combine": ["replace", "add", "subtract", "intersect"]}},
    }},
    "set_selection": {"types": list(VARIANTS["set_selection"][2]),
                      "combine": ["replace", "add", "subtract", "intersect"],
                      "modify": ["invert", *RADIUS_OPERATIONS], "radius_px": [0, 400]},
    "create_layer": {"types": list(VARIANTS["create_layer"][2]),
                     "initial": ["white", "black", "selection"], "generator": ["gradient"],
                     "adjustments": ["hsv", "levels", "curves"]},
    "edit_selection_content": {"operations": list(VARIANTS["edit_selection_content"][2]),
                               "destination": ["new_layer", "current_layer"], "clipboard": "Krita"},
    "transform_layer": {"scopes": ["layer", "selection_pixels"],
                        "operations": list(VARIANTS["transform_layer"][2]),
                        "selection_pixels": {"outside_canvas": "reject", "requires_selection": True},
                        "errors": {"selection_out_of_bounds": "源选区或变换后选区越界，画稿未改动"},
                        "resample": ["nearest", "smooth"], "pivot": "canvas_px", "angle_deg": "clockwise"},
    "resize_document": {"active_view": True, "resample": ["nearest", "smooth"],
                        "errors": {"geometry_reverted": "尺寸操作失败，已回滚",
                                   "geometry_uncertain": "无法确认结果，请重新读取画稿尺寸并核对画面"}},
    "apply_adjustment": {"scopes": ["layer", "selection"], "variants": {
        "hsv": ["hue_deg", "saturation", "value"],
        "levels": ["input_black", "input_white", "gamma", "output_black", "output_white"],
        "curves": {"channels": ["composite", "red", "green", "blue"], "point_range": [0, 1],
                   "config_example": {"channels": {"red": [[0, 0], [1, 0.5]]}}}},
        "paint_format": "standard sRGB RGBA/U8"},
    "read_region": {**REGION, "sources": ["pixels", "projection", "mask"],
                    "default_source": {"with_layer": "pixels", "without_layer": "projection"}},
    "write_region": {**REGION, "sources": ["pixels", "mask"], "default_source": "pixels",
                     "alpha": ["replace", "preserve"]},
}

# Common parameters are listed here. VARIANTS supplies any mode-specific fields.
# A question mark denotes an optional field. Examples show the shape of real
# commands. Use the current session to resolve IDs, paths and styles.
OPS = {
    "apply_tool": ("执行 Krita 原生吸管、油漆桶、渐变或魔棒", "document, layer, tool, options?", {"document": D, "layer": L, "tool": "sample_color", "point": [5, 6]}),
    "get_paint_state": ("读取活动视图的笔刷、颜色和渐变", "document", {"document": D}),
    "set_paint_state": ("局部更新活动视图绘画状态", "document, foreground?, background?, brush?, size?, opacity?, eraser?, gradient?", {"document": D, "foreground": "#845437"}),
    "list_resources": ("列出笔刷或渐变预设的 ID、显示名和文件名。设置绘画状态和绘画时使用 ID", "type, search?", {"type": "brush"}),
    "get_layer": ("读取节点属性和可编辑生成器／滤镜配置", "document, layer", {"document": D, "layer": L}),
    "transform_layer": ("变换静态图层、图组或选区像素。选区像素变换超出画布时拒绝写入", "document, layer, scope?, operation, resample?", {"document": D, "layer": L, "operation": "rotate", "angle_deg": 15}),
    "edit_selection_content": ("复制、剪切、粘贴或清除选区内容", "document, layer, operation", {"document": D, "layer": L, "operation": "copy_to_new_layer", "name": "Copy"}),
    "resize_document": ("改变画布尺寸、裁切或在保留 DPI 的情况下整图重采样", "document, mode", {"document": D, "mode": "crop", "rect": [0, 0, 64, 64]}),
    "apply_adjustment": ("使用原生 HSV、色阶或曲线滤镜", "document, layer, adjustment, config?, scope?", {"document": D, "layer": L, "adjustment": "hsv", "config": {"saturation": -0.25}}),
    "redo_edit": ("重做该文档下一笔已撤回插件编辑", "document, edit", {"document": D, "edit": "<edit>"}),
    "save_document": ("保存回原文件或为未命名文档首次保存 KRA", "document, expected_path?, expected_file_revision?, path?", {"document": D, "expected_path": f"{ART}/draft.kra"}),
    "status": ("连接状态、Krita 版本、活动文档及 AI 状态。include_styles=false 时省略 ai.styles",
               "include_styles?", {}),
    "describe": ("列出操作，或查看一个操作的字段和示例", "method?", {"method": "draw_strokes"}),
    "list_documents": ("列出本会话的画稿、文档标识及活动状态", "", {}),
    "get_document": ("读取画稿尺寸、横纵 DPI、根图层 UUID、当前图层、帧及色彩空间", "document?, include_file_revision?", {}),
    "create_document": ("新建画稿并显示，show=false 仅创建；默认 RGBA/U8、72 DPI",
                        "width, height, name?, color_model?, color_depth?, profile?, resolution?, show?",
                        {"width": 128, "height": 128, "name": "Icon"}),
    "open_document": ("打开本地文件，若同一路径已打开则复用；show 默认为 true", "path, show?", {"path": f"{ART}/source.kra"}),
    "activate_document": ("在 Krita 窗口显示指定画稿，供原生画笔和用户继续绘画", "document", {"document": D}),
    "list_layers": ("逐层返回 UUID、父组、位置、透明度及边界；同一组中 index 从底部开始", "document?", {"document": D}),
    "get_layer_style": ("读取原生 FX 总开关、描边、其他效果和 fingerprint。像素线稿属于图层内容。",
                        "document, layer", {"document": D, "layer": L}),
    "update_layer_style": ("局部修改原生 FX。enabled 控制整层，stroke.enabled 控制描边。纯色描边接受 color（#RRGGBB）、"
                           "width（0–250 整数像素）、position（inside/center/outside）、opacity（0–1，精度 1%）、"
                           "blend_mode（normal/multiply/screen/overlay/darken/lighten/difference/subtract/linear_dodge）。"
                           "expected 可传目标层当前的样式 fingerprint；实际修改返回可撤回的 edit。",
                           "document, layer, enabled?, stroke?, expected?",
                           {"document": D, "layer": L, "stroke": {"color": "#426a87", "width": 2, "position": "outside"}}),
    "get_selection": ("读取选区边界，可输出保留软边的灰度蒙版 PNG", "document?, include_mask?, path?", {"document": D, "include_mask": True}),
    "set_selection": ("构造选区、组合或调整边缘。支持矩形、椭圆、多边形、图层 Alpha、全选和灰度文件",
                      "document, type", {"document": D, "type": "rect", "rect": [1, 1, 8, 8]}),
    "read_region": ("按原尺寸读取 PNG。source=pixels 读取静态标准 sRGB RGBA/U8 绘画层并返回 fingerprint；projection 读取渲染结果",
                    "document, rect, layer?, source?, path?", {"document": D, "layer": L, "source": "pixels", "rect": [1, 1, 8, 8]}),
    "write_region": ("用等大的 PNG 写入绘画层像素（默认 source=pixels）或蒙版灰度（source=mask）。alpha=replace 或 preserve。未指定 mask 时使用当前选区，"
                     "没有选区时写入整个矩形。mask.type 支持 all、selection、layer_alpha、file（附 path）。expected 可传读取时的 fingerprint",
                     "document, layer, rect, path, mask?, alpha?, expected?, source?", {"document": D, "layer": L, "rect": [1, 1, 8, 8], "path": f"{ART}/patch.png", "alpha": "preserve"}),
    "preview": ("返回合成图或图层 PNG；可裁切和缩放，省略路径时创建临时文件", VIEW,
                {"document": D, "rect": [0, 0, 64, 48], "width": 128}),
    "compare": ("左侧是 before PNG，右侧是当前画面；两次取景和缩放应一致", VIEW + ", before",
                {"document": D, "before": f"{ART}/before.png", "width": 640}),
    "draw_strokes": ("绘制原生笔画，brush 取 list_resources 返回的 ID。mode 为 paint 或 erase。点为 [x,y] 或 [x,y,压力0–1]，opacity 为 0–1",
                     "document, layer, brush, color, size, strokes, opacity?, mode?",
                     {"document": D, "layer": L, "brush": "b) Basic-5 Size", "color": "#845437",
                      "size": 6, "opacity": 0.8, "strokes": [[[5, 10, 0.3], [20, 15, 0.8], [33, 12, 0.4]]]}),
    "fill_shape": ("纯色填充 rectangle、ellipse 或 polygon。前两种用 rect，多边形用 points",
                   "document, layer, shape, color, opacity?",
                   {"document": D, "layer": L, "shape": "rectangle", "color": "#946847", "rect": [4, 4, 32, 24]}),
    "create_layer": ("新建绘画层、组、填充层、滤镜层或蒙版。above 指下方的相邻节点，蒙版必须指定 parent",
                     "document, name, type?, above?", {"document": D, "name": "Details", "above": L}),
    "update_layer": ("调整图层属性或堆叠位置。above 是同一父组的下方相邻层，opacity 为 0–255，blending_mode 支持 " + ", ".join(BLEND_MODES),
                     "document, layer, name?, visible?, opacity?, parent?, above?, locked?, alpha_locked?, blending_mode?, inherit_alpha?, pass_through?, config?", {"document": D, "layer": L, "opacity": 200}),
    "set_active_layer": ("在画稿中选中指定图层，以便在 Krita 中继续操作", "document, layer", {"document": D, "layer": L}),
    "duplicate_layer": ("创建可独立编辑的原生节点副本，放在原层上方。支持静态绘画层和组，可带透明蒙版", "document, layer, name?", {"document": D, "layer": L}),
    "delete_layer": ("删除指定静态层或组并记录可撤回的结构编辑。锁定成员或有外部克隆引用时拒绝删除", "document, layer", {"document": D, "layer": L}),
    "merge_down": ("合并同组相邻、可见、100% 不透明度、普通混合、无子蒙版或样式、未继承透明度的静态绘画层。layer 是上层，expected_lower 是预期下层，返回结果层 ID",
                   "document, layer, expected_lower", {"document": D, "layer": L, "expected_lower": "<lower layer UUID>"}),
    "undo_edit": ("撤销该文档最近一笔插件编辑；edit 取自写操作的返回值", "document, edit", {"document": D, "edit": "<edit>"}),
    "ai_status": ("查询 AI Diffusion 连接和可用样式；用 styles[].id 指定样式", "", {}),
    "refine": ("提交 1–3 个候选；context 选 canvas 或 layer，context_rect 必须包含蒙版。"
               "mask.type 选 layer_alpha、selection 或 rect，后者还需 rect。references 最多两张。",
                "document, layer, prompt, mask?, context?, context_rect?, references?, candidates?, style?, strength?, seed?",
               {"document": D, "layer": L, "prompt": "修复选区内断开的线条，保留原有轮廓与配色。",
                "context": "canvas", "mask": {"type": "layer_alpha"}, "candidates": 1}),
    "job_status": ("查询排队、进度、错误或候选 PNG。ready 时可应用；bounds 是 PNG 在画布上的位置",
                   "job", {"job": "<job>"}),
    "cancel_job": ("取消指定插件作业，并丢弃迟到的结果", "job", {"job": "<job>"}),
    "apply_result": ("把从零起算的候选放回原位置。target=new_layer 默认新建图层，layer 在原静态绘画层上按软蒙版写回并保留原透明度",
                     "document, job, candidate?, name?, target?", {"document": D, "job": "<job>", "candidate": 0, "target": "new_layer"}),
    "save_copy": ("另存完整分层 KRA 副本到新路径", "document, path", {"document": D, "path": f"{ART}/revision.kra"}),
    "export_png": ("导出合成图或单个图层、图组；保留透明区域，可选取景及缩放",
                   "document, path, layer?, rect?, width?", {"document": D, "layer": L, "path": f"{ART}/details.png"}),
}


def parameter_fields(parameters):
    return [part.strip() for part in parameters.split(",") if part.strip()]


COMMON_FIELDS = {name: parameter_fields(entry[1]) for name, entry in OPS.items()}
REQUIRES_DOCUMENT = frozenset(name for name, fields in COMMON_FIELDS.items() if "document" in fields)


def _conditions(method, params):
    if method == "apply_tool" and params["tool"] == "fill":
        options = params.get("options", {})
        if not isinstance(options, dict) or options.get("mode", FILL_MODES[0]) not in FILL_MODES:
            raise ValueError("apply_tool fill: options.mode must be contiguous or selection")
        params = {**params, "options.mode": options.get("mode", FILL_MODES[0])}
    for rule in CONDITIONS.get(method, ()):
        if "if_present" in rule and rule["if_present"] not in params:
            continue
        if all(params.get(key) in (value if isinstance(value, list) else [value])
               for key, value in rule.get("when", {}).items()):
            yield rule


def validate(method, params):
    if method not in OPS:
        return
    fields = COMMON_FIELDS[method].copy()
    if method in VARIANTS:
        selector, default, variants = VARIANTS[method]
        value = params.get(selector, default)
        if not isinstance(value, str) or value not in variants:
            raise ValueError(f"{method}: {selector} must be one of {', '.join(variants)}")
        fields.extend(parameter_fields(variants[value]))
    required = {f for f in fields if not f.endswith("?")}
    allowed = {f.rstrip("?") for f in fields}
    if method == "status" and type(params.get("include_styles", True)) is not bool:
        raise ValueError("include_styles must be a boolean")
    for rule in _conditions(method, params):
        required.update(rule.get("required", ()))
        allowed.difference_update(rule.get("forbidden", ()))
        if "only" in rule:
            allowed.intersection_update(rule["only"])
    missing = required - params.keys()
    extra = params.keys() - allowed
    if missing or extra:
        raise ValueError(f"{method}: missing={sorted(missing)}, unexpected={sorted(extra)}; use describe")


def describe(params):
    method = params.get("method")
    if method is None:
        ai = CATEGORIES["ai_diffusion"]
        return {"protocol": 1, "operations": list(OPS), "categories": CATEGORIES, "groups": {
            "core": [name for name in OPS if name not in ai], "ai_diffusion": ai}}
    if method not in OPS:
        raise ValueError("Unknown operation: " + str(method))
    summary, parameters, example = OPS[method]
    details = dict(DETAILS.get(method, {}))
    if method in CONDITIONS:
        details["conditions"] = CONDITIONS[method]
    if method in VARIANTS:
        selector, default, variants = VARIANTS[method]
        extras = dict.fromkeys(f.rstrip("?") + "?" for fields in variants.values() for f in parameter_fields(fields))
        parameters = ", ".join((parameters, *extras)) if extras else parameters
        details["variant_parameters"] = {"field": selector, "default": default, "choices": variants}
    result = {"method": method, "summary": summary, "parameters": parameters, "example": example}
    if details:
        result["details"] = details
    return result
