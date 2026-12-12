# Krita Agent Bridge

[简体中文](README.zh-CN.md) · [Download the plugin and examples (ZIP)](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip)

With this plugin, you can ask Codex to edit a drawing you have open in Krita.

Say you've finished a poster and need a second version without the title. If the title is on its own layer, try sending this in a Codex chat.

> Export two PNGs to my desktop. Keep the title in the first one and hide the “Title” layer for the second. Turn the title back on when you're done.

You can also ask Codex to give a sticker a white outline, recolor a layer or save a layered KRA copy. **Codex edits the open document directly, so try it on a copy first.**

## Install the Krita plugin

We tested these steps on Windows with Krita 5.3.4. You'll also need [Python for Windows](https://www.python.org/downloads/windows/). We recommend 3.11. You don't need to write code to use Codex.

1. [Download the ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/archive/refs/heads/main.zip). Right-click it and choose **Extract All**. Open `Krita-Agent-Bridge-main` and look for the `dist`, `skill` and `examples` folders.
2. In Krita, choose **Tools → Scripts → Import Python Plugin from File…**. Open `dist` and select `Krita-Agent-Bridge-1.1.0.zip`. **Leave this inner ZIP intact.**
3. Go to **Settings → Configure Krita → Python Plugin Manager** and check **Krita Agent Bridge**. Save your work, quit Krita and reopen it.

Look under **Tools → Scripts**. If you see **Krita Agent Bridge · Connection status**, the plugin is running.

## Connect Codex

The `skill` folder contains the instructions and scripts Codex uses to control Krita. If you only want to run the Python example, skip to [Draw a scene with Python](#draw-a-scene-with-python).

1. Open the `skill` folder from the download. Copy the entire `krita-agent-bridge` folder inside it.
2. Press **Win + R**, type `%USERPROFILE%` and press **Enter**. Open `.agents`, then `skills`. Create either folder if it's missing.
3. Paste the folder you copied into `skills`. Open `krita-agent-bridge` and check that you see `SKILL.md` and `scripts` directly inside it.

Open a drawing in Krita. Start a new chat in Codex and send this message.

> Use $krita-agent-bridge to tell me which drawing is open and list its layers. Don't change anything yet.

Compare the names with the Layers panel in Krita. If they match, you're ready to edit.

## Draw a scene with Python

The download includes a script that draws this scene in Krita. You can run it as soon as the plugin is installed, even if you don't use Codex.

![A sailboat on a mountain lake at sunset, drawn by the example script](docs/images/demo.png)

1. Leave Krita open. In File Explorer, open `Krita-Agent-Bridge-main` and stay in the folder where you can see `examples`.
2. Click the address bar, type `cmd` and press **Enter**.
3. Paste the command below into the window that opens and press **Enter** again.

```shell
python examples/hello_krita.py --output hello-krita.png
```

Krita opens a new document and the script saves `hello-krita.png` in the folder you started from. Click the eye next to `Last ferry` in the Layers panel to hide the boat. Click again to bring it back.

To keep the layers for later, save the document as a `.kra` file in Krita.

<details>
<summary>Having trouble connecting or running the example?</summary>

- **Codex can't find the skill?** Press **Win + R** and open `%USERPROFILE%\.agents\skills\krita-agent-bridge`. You should see `SKILL.md` immediately. Check for an extra folder with the same name.
- **`offline`** — Make sure Krita is running with the plugin enabled and close any open dialogs.
- **`choose_session`** — Save your work and leave just one copy of Krita running.
- **Windows can't find `python`?** Replace `python` with `py` at the start of the command.
- **File already exists?** Change `hello-krita.png` to a fresh filename and run the command again.

</details>

Keep the plugin's state folder private. Programs that can write to it can read and change your artwork. [Security guide](SECURITY.md)

Individual downloads · [Krita plugin ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/Krita-Agent-Bridge-1.1.0.zip) · [Codex skill ZIP](https://github.com/biubiuHui/Krita-Agent-Bridge/raw/main/dist/krita-agent-bridge-skill-1.1.0.zip)

[More examples](examples/README.md) · [Installation and upgrades](docs/installation.md) · [API reference](docs/api-reference.md) · [Contributing](CONTRIBUTING.md) · [GPL-3.0-only](LICENSE)
