# Security and privacy

## Report a security issue privately

If this repository has GitHub private vulnerability reporting enabled, use **Security → Report a vulnerability**. Otherwise, contact a maintainer privately through a channel they have published. If no private contact is listed, request a private contact method without disclosing the issue. Keep sensitive details out of public issues, comments and pull requests.

Include the plugin version, Krita version, operating system, impact and minimal steps using a disposable drawing. Redact personal paths, prompts and identifiers. Please keep original artwork and complete session folders private.

## Who can control Krita

**Enable the plugin only in an account where you trust the other programs running as that user.** Once enabled, it starts processing requests when Krita starts. The bridge uses local files and opens no network listener. Access depends on filesystem permissions. There is no per-client authentication or approval dialog. Session IDs and request digests provide no access control.

A program that can write to the session inbox can ask Krita to open files, inspect or change artwork, save documents, export images and read or change clipboard images. These operations use Krita's permissions. The state folder does not restrict where Krita can read or write files.

- Run Krita and the client as the same ordinary user. Keep the [state folder](docs/installation.md#state-folder-and-permissions) private, including any `KRITA_AGENT_BRIDGE_HOME` override. Avoid shared and synced locations.
- Review scripts and agents before giving them access. An agent may send prompts, results or previews to its provider.
- Optional AI refinement passes prompts, image context, masks and any references to a local ComfyUI connection through Krita AI Diffusion. **The default context is the entire rendered canvas**, even for a small edit. Review the backend's settings and use `context_rect` to limit the area.

## Sharing project files

Use the versioned archives in `dist/` to share a release. A local checkout can also contain Git history, compiled Python caches, logs and private configuration. Follow the [pre-publication checks](CONTRIBUTING.md#check-privacy-before-sharing) before pushing a repository or sharing modified packages.

## What remains on disk

| Data | Retention |
| --- | --- |
| Requests | Plain JSON can include paths and prompts. The plugin normally removes each inbox file after processing. Interrupted requests can remain. |
| Receipts | Results can include paths, document metadata and error messages. After 30 days, eligible successful responses may be compacted. Their IDs and digests remain. Failed and unfinished requests are excluded. |
| Automatic previews | Unmodified previews marked as bridge-owned may be deleted after seven days. |
| Explicit outputs and AI candidates | Named outputs stay where you saved them. Candidate PNGs use a separate temporary directory and can disappear when jobs are evicted or the plugin exits. |

Automatic maintenance runs during idle time in a later session and requires a clean shutdown marker. **There is no guaranteed deletion deadline.** Other applications, clipboard history and AI backends can retain their own copies.

To stop access, stop clients, disable the plugin and restart Krita. Before [removing session data](docs/installation.md#upgrade-or-uninstall), check pending edits and save any previews you need. Removing receipts also removes the evidence used to recognize retries.
