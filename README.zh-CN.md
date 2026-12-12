# Krita Agent Bridge

[English](README.md) · [示例脚本](examples/README.md#中文使用说明) · [接口参考](docs/api-reference.md)

Krita Agent Bridge 是一款 Krita 插件，让 AI 智能体或本机 Python 脚本直接操作画稿。脚本可以调用 Krita 原生笔刷和图层，无需安装 AI 模型或启动服务器。

- 用笔刷预设绘画，填充形状，绘制渐变。
- 编辑图层、选区和蒙版，预览、撤销或重做修改。
- 保存分层 KRA 文件，或导出 PNG 图片。

## 安装

已在 Windows 和 Krita 5.3.4 上测试。请使用支持 Python 插件的 Krita，并为客户端单独安装 Python，推荐 3.11 版。

| 下载 | 使用方法 |
| --- | --- |
| [Krita 插件 ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/Krita-Agent-Bridge-1.1.0.zip) | 保持压缩，直接导入 Krita。 |
| [客户端与智能体 Skill ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/krita-agent-bridge-skill-1.1.0.zip) | 解压到运行 Krita 的电脑上。 |

1. 保存当前画稿。在 Krita 中选择 **工具 → 脚本 → 从文件导入 Python 插件**，选中第一个 ZIP。
2. 打开 **设置 → 配置 Krita → Python 插件管理器**，勾选 **Krita Agent Bridge**，重启 Krita。
3. 保持 Krita 运行。用终端进入第二个 ZIP 解压出的 `krita-agent-bridge` 文件夹，确认能看到 `SKILL.md`，再运行下面两条命令。

```shell
python scripts/client.py status
python scripts/client.py list_documents
```

第一条命令返回 `"ok": true` 就表示连接成功。第二条命令会列出已打开的画稿，当前没有画稿时列表为空。若提示 `choose_session`，请按[连接指南](docs/troubleshooting.md#cant-connect)选择实例。

**使用 Codex 时**，把解压出的整个文件夹放到 `~/.agents/skills/krita-agent-bridge/`。新建对话，试着说「用 $krita-agent-bridge 列出当前画稿的所有图层」。

**隐私提示**　能写入插件状态目录的程序可以读取、修改画稿和保存文件。请勿共享这个目录。[安全说明](SECURITY.md)

## 运行绘画示例

克隆仓库或[下载并解压源码](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip)，在仓库根目录运行以下命令。请使用尚不存在的输出文件名。

```shell
python examples/hello_krita.py --output hello-krita.png
```

脚本会在新画稿中绘制《Sunset Passage》，导出 PNG，并保留可继续编辑的图层。

![示例脚本绘制的黄昏山湖与帆船](docs/images/demo.png)

[安装与升级](docs/installation.md) · [快速上手](docs/quickstart.md) · [常见问题](docs/troubleshooting.md) · [参与贡献](CONTRIBUTING.md) · [GPL-3.0-only](LICENSE)
