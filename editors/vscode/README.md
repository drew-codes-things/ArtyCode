# Arty for VS Code

ArtyCode's own VS Code extension. It starts `arty-cli acp`, shows the chat in a side panel, shows each file change as
a diff in the editor before you answer, and asks your permission in a VS Code question. It works with Arty or any
OpenAI-compatible server, because ArtyCode itself decides which one to talk to. No other extension is needed.

## Install

1. Install ArtyCode and log in once in a terminal: `arty-cli login`. The panel has no place to type a key.
2. Build the package from the ArtyCode folder: `python3 editors/vscode/package_vsix.py` (writes
   `editors/vscode/Arty-for-VS-Code.vsix`; it uses only the Python standard library).
3. In VS Code open the Extensions view, choose the `...` menu, then **Install from VSIX...** and pick the file. Or run
   `code --install-extension Arty-for-VS-Code.vsix`.

There is no store listing. VS Code 1.80 or newer is needed.

## Use

Open a folder, then the Arty icon in the activity bar. Type a request and press Enter (Shift+Enter for a new line).
ArtyCode works in the first folder of the workspace.

- **Stop** (the panel button or the `Arty: Stop` command) ends the running step, as Esc does in a terminal.
- **Ask Arty about this** (right-click in an editor, or the command palette) attaches your selection, or the cursor
  line when nothing is selected, as a chip above the input showing the file and line range. Remove it with its x before
  sending. Save the file first (Arty reads the saved copy). A question box opens at once: type "explain this" to send, or press Escape to keep the chip and write in the
  panel. The attachment remembers the file's content when you picked it. If the file has changed by the time Arty reads
  it, the range follows the same lines when they moved; if they cannot be found it is not attached and Arty says so.
  Files that look like secrets, files the project ignores and files outside the folder are never attached. A request
  such as "change it" goes through the usual diff and permission question. In a terminal the same thing is
  `@path:10-40` in a message.
- **Arty: New chat** stops ArtyCode and starts a fresh conversation.
- **Arty: Open settings** opens the settings below.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `arty.cliPath` | `arty-cli` | The program to start. A full path is used as it is. A bare name is looked up by the extension itself, only in absolute folders of the PATH (never the current or project folder), and the full path found is what gets started. On Windows the default `arty-cli` is first looked for as `arty-cli.exe` in the ArtyCode install (`%ARTY_CLI_HOME%` or `%LOCALAPPDATA%\arty-cli`, then `venv\Scripts`), and a name without an extension gets `.exe`. A relative path, and on Windows a `.cmd` or `.bat` file, is refused. The program is started without a shell. |
| `arty.extraArgs` | `[]` | Arguments placed after `acp`, one per entry, such as `--auto-edit` or `--model`. They are passed as a list, never through a shell. |

Both settings are machine-scoped: only your user settings are read, and a `.vscode/settings.json` inside a project is ignored, so a project cannot choose which program starts or switch permission asks off. Changes apply to the next chat.

## Permissions and edits

ArtyCode decides what needs asking exactly as in a terminal. When it asks, the extension opens the proposed change as
a diff (when it is inside the workspace folder, with links resolved) and shows a modal question with the choices
ArtyCode offers. Closing the question counts as no. The extension does not offer file reading or writing to ArtyCode:
ArtyCode's own tools do that, inside its sandbox and rules. Save your files before asking, as unsaved changes are not
seen.

## Tests

```
cd editors/vscode
node --test test/*.test.js
```

The tests cover the message framing, routing, path checks, escaping and an end-to-end run against a fake agent. They
do not start VS Code.
