# Krita Agent Bridge

[简体中文](README.zh-CN.md) · [Examples](examples/README.md) · [API reference](docs/api-reference.md)

Krita Agent Bridge lets an AI agent or a Python script draw and edit in a running copy of Krita. It uses Krita’s own brushes and layers. You can run the scripts locally without an AI model or a server.

- Paint with brush presets, fill shapes and apply gradients.
- Edit layers, selections and masks. Preview changes, undo edits and redo them.
- Save a layered KRA or export a PNG.

## Install

Tested on Windows with Krita 5.3.4. Use a build with Python plugin support and a separate Python interpreter for the client. Python 3.11 is recommended.

| Download | What to do |
| --- | --- |
| [Krita plugin ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/Krita-Agent-Bridge-1.1.0.zip) | Keep this ZIP intact. Import it into Krita. |
| [Client and agent Skill ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/krita-agent-bridge-skill-1.1.0.zip) | Extract this ZIP on the same computer. |

1. Save your work. In Krita, choose **Tools → Scripts → Import Python Plugin from File…** and select the plugin ZIP.
2. Open **Settings → Configure Krita → Python Plugin Manager**, enable **Krita Agent Bridge** and restart Krita.
3. Keep Krita open. In a terminal, enter the extracted `krita-agent-bridge` folder containing `SKILL.md` and run the following commands.

```shell
python scripts/client.py status
python scripts/client.py list_documents
```

If the first command returns `"ok": true`, the connection works. The second lists open drawings. An empty list is fine. If you see `choose_session`, follow the [connection guide](docs/troubleshooting.md#cant-connect).

**Using Codex?** Copy the entire extracted folder to `~/.agents/skills/krita-agent-bridge/`. Start a new chat and try “Use $krita-agent-bridge to list the layers in my active drawing.”

**Privacy.** Programs with write access to the bridge’s state folder can read and change artwork and save files. Keep that folder private. [Security guide](SECURITY.md)

## Draw your first example

From a checkout or an extracted copy of the [repository](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip), run this command at the repository root. Choose a new output filename.

```shell
python examples/hello_krita.py --output hello-krita.png
```

The script draws *Sunset Passage* in a new document, exports the PNG and leaves the layers open in Krita.

![Sunset Passage, a sailboat on a mountain lake drawn by the example script](docs/images/demo.png)

[Installation and upgrades](docs/installation.md) · [Quickstart](docs/quickstart.md) · [Troubleshooting](docs/troubleshooting.md) · [Contributing](CONTRIBUTING.md) · [GPL-3.0-only](LICENSE)
