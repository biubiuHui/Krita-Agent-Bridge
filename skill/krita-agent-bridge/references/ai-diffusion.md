# 使用 Krita AI Diffusion 局部重绘

1. 调用 `ai_status`。仅在 `ready` 为真时提交作业，样式 ID 从 `styles` 选择。当前适配器使用 Krita AI Diffusion 1.53.x 和已连接的本机 ComfyUI，文档和目标层需为 RGBA/U8。不可用时把返回的 `state` 或 `error` 告知用户。
2. 用 `refine` 指定文档、目标层和提示词。`mask.type` 可取 `selection`、`layer_alpha` 或 `rect`。前两种分别使用手绘选区和图层的透明度，矩形另传 `rect`。`context` 决定提供给模型的参考内容。选 `canvas` 时会保护目标上方可见图层覆盖的像素，选 `layer` 时可处理被前景挡住的部分。`context_rect` 应覆盖整个编辑范围。参考图、候选数量及其他可选参数从当前实例的 `describe` 获取。
3. 保留返回的 `job` 并轮询 `job_status`。在 `ready` 时按 `bounds` 定位候选，打开 `candidates[].path` 查看实际图像。`failed`、`cancelled` 为终态，用户取消时用 `cancel_job`。
4. 用 `apply_result` 应用选中的 `candidate`，索引从零开始，默认会在目标上方新建绘画层。若 `describe` 列出 `target` 且用户要改原层，可选 `target=layer`，按软蒙版更新静态绘画层颜色并保留原透明度。带子蒙版或 FX 的目标使用独立结果层。如插件报告目标或参考画面已变化，重新读取画稿并判断是否需要重新生成。候选 PNG 的透明通道保存了编辑蒙版，直接当作目标层的透明度会改变原来的边缘。
5. 用户要保留多版候选时，在作业仍可用时复制实际 PNG，并记录显示编号与候选索引、画布位置、提示词、样式和种子。候选文件属于临时作业，长期档案应放在项目约定的位置。
