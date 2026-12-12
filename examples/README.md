# Krita Agent Bridge examples

[简体中文](#中文使用说明)

Start Krita with [the plugin enabled](../docs/installation.md). Run these commands from the repository root. Each script creates one new document, exports a PNG and leaves the layered drawing open. Keep the new tab active until the command finishes. Save the drawing as a KRA in Krita if you want to keep the editable layers.

| Command | What to look for |
| --- | --- |
| `python examples/hello_krita.py --output hello-krita.png` | A mountain lake poster. Inspect the editable sky and water gradient, the native shape fills and the separate reflection and sailboat layers. |
| `python examples/layer_editing.py --output fish.png` | Two fish. The script duplicates the left fish, moves the copy and changes its hue. It uses the same edit ID to undo and redo the color change. |
| `python examples/brush_outline.py --output mushroom.png` | A transparent sticker. The [Skill helper](../skill/krita-agent-bridge/scripts/brush_outline.py) traces the silhouette and Krita paints the outline on the Ink layer. |

Only the sticker needs Pillow in the external Python interpreter (`python -m pip install Pillow`) and the **b) Basic-1** brush preset enabled in Krita.

Use a fresh PNG filename in an existing directory for each run. The JSON result includes the output path, session and document ID. With several instances open, add `--session SESSION_UUID` using the ID shown under **Tools → Scripts → Krita Agent Bridge** in your target window.

The scripts use the [repository client](../skill/krita-agent-bridge/scripts/client.py) by default. To use a trusted extracted Skill, add `--client "/path/to/krita-agent-bridge/scripts/client.py"`. Keep its `brush_outline.py` alongside the client.

## 中文使用说明

在 Krita [启用插件](../docs/installation.md)并重启后，从仓库根目录运行上表中的命令。每次只新建一幅画稿。绘制期间请保持新画稿处于活动状态。输出文件名可以使用相对路径，目录需要已存在，PNG 不能重名。完成后可在 Krita 将新画稿另存为 KRA 以保留图层。

- `hello_krita.py` 使用可编辑渐变填充层和原生几何形状绘制山湖日落。可分别调整天空与湖水的渐变、倒影和帆船。
- `layer_editing.py` 复制小鱼图层，移动副本并调色，再用同一个编辑回执撤回和重做调色。
- `brush_outline.py` 绘制透明背景的蘑菇贴纸。只有此示例需要在外部 Python 中安装 Pillow，并在 Krita 启用 **b) Basic-1** 笔刷。Skill 负责提取轮廓，Krita 在独立图层上绘制描边。

多实例时请在 Krita 的「工具 → 脚本 → Krita Agent Bridge」查看会话编号，给命令加上 `--session 实际会话编号`。默认使用仓库中的客户端。若使用解压后的可信 Skill，可加上 `--client "解压目录/krita-agent-bridge/scripts/client.py"`，并保留客户端同目录的描边脚本。
