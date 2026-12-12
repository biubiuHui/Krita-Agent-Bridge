# Krita Agent Bridge

[English](README.md) · [下载插件和示例（ZIP）](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip)

装好这个插件后，你在 Codex 里说想怎么改图，改动就会出现在 Krita 的画布上。

比如，你画了一张海报，标题单独放在一个图层上。交稿时想导出两版，可以把这句话发给 Codex。

> 把这张海报导出两份 PNG 到桌面。一份保留标题，另一份隐藏「标题」图层。导出后把标题显示回来。

你也可以让它给贴纸加白边、给某个图层换颜色，或者另存一份分层的 KRA 文件。**第一次试用，建议先打开画稿的副本。**

## 装到 Krita 里

下面以 Windows 和 Krita 5.3.4 为例。电脑上还需要装 [Python](https://www.python.org/downloads/windows/)，推荐 3.11 版。用 Codex 时不需要写代码。

1. [下载 ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip)，右键选择「全部解压」。打开 `Krita-Agent-Bridge-main` 文件夹，找到 `dist`、`skill` 和 `examples`。
2. 打开 Krita，选 **工具 → 脚本 → 从文件导入 Python 插件**。进入 `dist`，选中 `Krita-Agent-Bridge-1.1.0.zip`。**里面这个 ZIP 不要解压。**
3. 在 **设置 → 配置 Krita → Python 插件管理** 里勾选 **Krita Agent Bridge**。保存画稿，退出并重新打开 Krita。

在 **工具 → 脚本** 里看到 **Krita Agent Bridge · 连接状态**，就说明插件装好了。

## 让 Codex 找到插件

如果你不用 Codex，可以直接跳到[试画一张图](#试画一张图)。

1. 打开下载包里的 `skill` 文件夹，把里面的 `krita-agent-bridge` 文件夹整个复制下来。
2. 按 **Win + R**，输入 `%USERPROFILE%`，按回车。打开 `.agents`，再打开里面的 `skills`。如果找不到，就依次新建这两个文件夹。
3. 粘贴到 `skills` 里。打开 `krita-agent-bridge`，应该能直接看到 `SKILL.md` 和 `scripts`。

在 Krita 里打开一张画。然后去 Codex 新建对话，先问问它能不能看到你的图层。

> 用 $krita-agent-bridge 看看我打开的是哪张画，里面有哪些图层？先别改图。

把回复和 Krita 的图层面板对照一下。名字对得上，就可以开始改图了。

## 试画一张图

下载包里有个 Python 脚本，能在 Krita 里画出下面这张图。装好 Krita 插件就能运行，不需要 Codex。

![示例画稿，夕阳下的山湖和帆船](docs/images/demo.png)

1. 保持 Krita 运行。打开 `Krita-Agent-Bridge-main`，停在能看到 `examples` 的那一层。
2. 点击文件资源管理器顶部的地址栏，输入 `cmd`，按回车。
3. 把下面这行命令粘贴到弹出的窗口里，再按回车。

```shell
python examples/hello_krita.py --output hello-krita.png
```

Krita 会新建一张画。命令运行完，刚才的文件夹里会多出 `hello-krita.png`。点一下图层面板里 `Last ferry` 旁边的眼睛，帆船就会消失。再点一下，它就回来了。

以后还想改这张画，记得在 Krita 里另存为 `.kra` 文件，保留所有图层。

<details>
<summary>没连上，或者示例没跑起来？</summary>

- **Codex 找不到插件**　按 **Win + R**，输入 `%USERPROFILE%\.agents\skills\krita-agent-bridge`，按回车。确认能直接看到 `SKILL.md`，中间没有多套一层同名文件夹。
- **提示 `offline`**　确认 Krita 已打开，插件已启用，并关掉弹出的对话框。
- **提示 `choose_session`**　你可能同时开了几个 Krita。先保存画稿，只保留要用的那一个。
- **找不到 `python`**　把命令开头的 `python` 换成 `py` 试试。
- **提示文件已存在**　把 `hello-krita.png` 换成新文件名再运行。

</details>

为保护画稿，请勿共享插件的状态文件夹。能往里面写入文件的程序也能操作你的画稿。[安全说明](SECURITY.md)

单独下载　[Krita 插件 ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/Krita-Agent-Bridge-1.1.0.zip) · [Codex 文件 ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/krita-agent-bridge-skill-1.1.0.zip)

[更多示例](examples/README.md#中文使用说明) · [安装与卸载](docs/installation.md) · [接口参考](docs/api-reference.md) · [参与开发](CONTRIBUTING.md) · [GPL-3.0-only](LICENSE)
