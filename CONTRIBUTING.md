# Contributing to Krita Agent Bridge

Start with the [architecture](docs/architecture.md), [protocol reference](docs/api-reference.md) and [small drawing examples](examples/README.md). Bug reports in English or Chinese are welcome. Use disposable drawings and remove personal information. Report security issues [privately](SECURITY.md).

## Set up an external Python environment

Use Python 3.11 for the following commands. Create a virtual environment with `python -m venv .venv`. Activate it with `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in a POSIX shell. Install the test dependencies there. Krita supplies its own Python, Qt and `krita` module.

```shell
python -m pip install -r requirements-dev.txt
python build.py
python build.py --check
python scripts/generate_api.py --check
python -m flake8
python -m unittest discover -s tests -p "test_*.py" -v
python tests/brush_outline_geometry.py
```

The plugin and command-line client require no pip dependencies. The last test uses Pillow. Flake8 checks for syntax errors and Pyflakes diagnostics. The GitHub workflow runs the portable checks on Windows and Linux with Python 3.11 and 3.12. These jobs do not start Krita.

## Change a command

1. Look for a compatible option on an existing method. Keep protocol 1 method names, defaults and the meanings of existing fields stable. Include a short example of what the user will do.
2. Update [catalog.py](krita_agent_bridge/catalog.py) and the matching dispatcher. Use `VARIANTS` and `CONDITIONS` for mode-specific parameters. Add any new English summary to [generate_api.py](scripts/generate_api.py) and run `python scripts/generate_api.py`.
3. Add a regression test. For a write, check document isolation, error handling and the effect on undo and redo. Validate first and retain the original state until the change succeeds.
4. Update relevant examples, the two READMEs and Skill guidance. Edit `krita_agent_bridge/client.py` as the canonical client. The build synchronizes `skill/krita-agent-bridge/scripts/client.py`.
5. Review the file lists at the top of [build.py](build.py) for new modules, tests and assets. Rebuild the installers before running the tests. Include the synchronized client and matching installer ZIPs in a change that affects them.

## Check native behavior

Save your work first. Use a separate desktop session if practical. The GUI suite opens a real Krita window, drives native tools and temporarily uses the system clipboard. It attempts to restore clipboard data, so save anything important first. Keep the test window undisturbed. Substitute the path to your own runner.

```shell
python tests/native_smoke.py --runner "C:\path\to\kritarunner.com"
python tests/native_smoke.py --runner "C:\path\to\kritarunner.com" --gui
```

The runner loads the packaged plugin and client in a temporary workspace. To test installation too, append `--importer "C:\path\to\Krita\share\krita\pykrita\plugin_importer\plugin_importer.py"` using the script from your trusted Krita installation. This imports into temporary resources and checks every installed file.

The GUI suite also renders and checks all three examples. Add `--demo-output preview.png` to the GUI command to save the verified poster to a **new** file for comparison with [the README preview](docs/images/demo.png). AI candidate tests use a synthetic result. Report live model tests separately.

## Check privacy before sharing

Review the staged changes, artwork and archive contents for private information before uploading. Git author, committer and tagger names and email addresses become public when you share the history. To keep development history private, start a new repository from the reviewed source bundle.

## Prepare a release

- Update `krita_agent_bridge/version.py`, the changelog, versioned links and installation instructions. Review staged files for private paths, addresses, session data, credentials and artwork. Verify the public contact route described in [SECURITY.md](SECURITY.md).
- Run the portable and native checks above. Test a fresh installation from the plugin ZIP in a separate profile, then check `status` and follow the [quickstart](docs/quickstart.md).
- Run `python build.py --release` and `python build.py --release --check`. The source ZIP contains only the manifest files and the two matching installers. Compare SHA-256 with the generated sums for these exact files. Compression can vary by toolchain.
- Verify a fresh checkout contains all required files before tagging. A maintainer can push a matching `vX.Y.Z` tag to trigger [the draft workflow](.github/workflows/release.yml). Review the four attachments, release notes and native test results before publishing the draft manually.

This project, including the plugin, Skill, examples and documentation, uses [GPL-3.0-only](LICENSE). Submit only work you have permission to share under these terms.
