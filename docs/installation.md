# Install Krita Agent Bridge

[English overview](../README.md) · [中文首页](../README.zh-CN.md) · [Quickstart](quickstart.md) · [Troubleshooting](troubleshooting.md)

The **plugin** runs inside Krita. A separate **client** sends local requests from a terminal, script or agent. Install both parts on the same machine, under the same trusted user account.

| Component | What you need |
| --- | --- |
| Krita | Windows with Krita 5.3.4 and Python plugin support is the tested setup. Other Krita versions, Linux and macOS remain unverified. Native tool controls depend on Krita's UI. |
| Client | An external Python interpreter, preferably 3.11. Run `python --version` in a terminal. If your launcher is `py -3.11` or `python3`, substitute it consistently in these instructions. |
| Optional helpers | Pillow for tracing brush outlines. AI Diffusion and local ComfyUI only for AI refinement. |

## 1. Get the files

The [1.1.0 release](https://github.com/biubiuHui/Krita-Agent-Bridge/releases/tag/v1.1.0) includes a complete bundle with the examples and both installers. If you already have the source, the two installers are in `dist/`.

- [Krita-Agent-Bridge-1.1.0.zip](../dist/Krita-Agent-Bridge-1.1.0.zip) contains the plugin for Krita's importer.
- [krita-agent-bridge-skill-1.1.0.zip](../dist/krita-agent-bridge-skill-1.1.0.zip) contains the standalone client, agent instructions and helper scripts.

If you have the source, build both archives at the repository root with `python build.py`. You can run the client directly from the checkout without extracting the Skill.

## 2. Enable the plugin

**Before enabling it**, review the [local trust model](../SECURITY.md). Any program with write access to the state folder can submit commands. This includes reading and changing artwork, saving files, using the clipboard and, where configured, submitting AI jobs. Session and request IDs identify work. They provide no authentication.

1. Save your work. In Krita choose **Tools → Scripts → Import Python Plugin from File…** and select the intact **plugin ZIP**. The Skill ZIP and a source archive have a different layout.
2. Accept the prompt to enable it, or open **Settings → Configure Krita → Python Plugin Manager** and check **Krita Agent Bridge**.
3. Quit and reopen Krita. The plugin now accepts local requests automatically. Under **Tools → Scripts**, select **Krita Agent Bridge** to view the session ID. Close the dialog before running commands.

See [Krita's Python plugin installation guide](https://docs.krita.org/en/user_manual/python_scripting/install_custom_python_plugin.html) for manual installation.

## 3. Connect a client

Choose one setup and keep Krita running.

**From a checkout**, run this at the repository root.

```shell
python skill/krita-agent-bridge/scripts/client.py status
```

**From the ZIPs**, extract the Skill ZIP, change to the folder containing `SKILL.md` and `scripts/`, then run the following command.

```shell
python scripts/client.py status
```

Expect `"ok": true`. Verify `result.version` and `result.session`. An empty document is fine. If several sessions appear, append `--session SESSION_UUID` using the actual ID from Krita. Continue to the [first drawing](quickstart.md) or [diagnose connection problems](troubleshooting.md).

**For an agent**, install the complete `krita-agent-bridge/` folder into its skills directory. For [Codex](https://developers.openai.com/codex/skills/), use `~/.agents/skills/`. Check that `~/.agents/skills/krita-agent-bridge/SKILL.md` exists without an extra nested directory. Start a new chat and ask “Use $krita-agent-bridge to list my open documents without changing them.” You can also copy the [source Skill folder](../skill/krita-agent-bridge) directly.

## Optional features

- For [brush outline tracing](../skill/krita-agent-bridge/references/outlines.md), run `python -m pip install Pillow` in the **external** environment that runs the helper. Ordinary drawing and native FX strokes use the standard client.
- For [AI refinement](../skill/krita-agent-bridge/references/ai-diffusion.md), configure Krita AI Diffusion 1.53.x with a connected local ComfyUI and an available style. Run the client with `ai_status` to inspect readiness. Simulated candidate handling has been tested. Live model generation remains unverified end to end.

## State folder and permissions

The client and plugin need read and write access to the same private local folder. The plugin also needs access to any input files and output directories you specify.

| Environment | Default state folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\KritaAgentBridge` |
| Other systems with `XDG_STATE_HOME` set | `$XDG_STATE_HOME/KritaAgentBridge` |
| Fallback | `~/.local/state/KritaAgentBridge` |

To change the location, set `KRITA_AGENT_BRIDGE_HOME` to the same absolute directory for **both** processes before starting them. The override names the state folder itself. Setting it in a terminal alone leaves an already running Krita unchanged. On non-Windows systems use filesystems supporting hard links for state and output files.

Keep this folder out of shared, synced and public directories. Each `sessions/<uuid>/` contains an inbox and receipts, and may include previews. They can reveal filenames, request details or artwork. After clean shutdown, idle maintenance can remove unchanged automatic previews after seven days and compact large successful receipts after 30 days. Explicit outputs, errors, pending requests and sessions without a valid shutdown marker are excluded. Save anything you want to keep to a named path.

## Upgrade or uninstall

**Switching from Krita Art Bridge?** Finish any outstanding requests, save your work and disable the old plugin first. Install both new ZIPs as described above. The renamed client uses a separate state folder and reads `KRITA_AGENT_BRIDGE_HOME`. Keep your old session files until you have checked the results of pending edits. Do not replay old requests in the new session.

**Upgrade.** Save work and stop clients. Import the new plugin ZIP, restart Krita and check `result.version`. Update the optional Skill folder from the matching ZIP, preserving any local customizations. Start a new agent chat and rediscover document IDs.

**Disable or remove.** Save work, stop clients, uncheck the plugin in Python Plugin Manager and restart Krita. For full removal, locate Krita's resource folder via **Settings → Manage Resources → Open Resource Folder**, close Krita and remove only `pykrita/krita_agent_bridge.desktop` and `pykrita/krita_agent_bridge/`. Remove the optional `krita-agent-bridge/` Skill from your agent separately.

Keep session data until you have checked pending requests and copied any previews you need. With all instances and clients closed, you can remove the bridge's session folders. If you configured a custom location, verify its contents first.

## Developer checks

Run from the repository root. Building synchronizes the bundled Skill client and writes both archives. The check compares generated content with the files on disk.

```shell
python build.py
python build.py --check
python -m unittest discover -s tests -p "test_*.py"
```

With Pillow installed, test the outline geometry. To exercise the ZIPs in a separate Krita process, replace the quoted path with your installation's `kritarunner` executable.

```shell
python tests/brush_outline_geometry.py
python tests/native_smoke.py --runner "C:\path\to\kritarunner.com" --gui
```

The native test uses temporary documents and a private state folder. The `--gui` variant needs Pillow and a desktop session, opens a window, and temporarily changes the clipboard. It attempts to restore the clipboard. Save important clipboard content first. Omit `--gui` for the runner checks without the extra window tests. See [Contributing](../CONTRIBUTING.md) for the full workflow.
