<div align="center">

# ArtyCode

**A coding assistant in your terminal: it reads, edits and runs code in the folder you start it in, and asks before it changes anything. It runs on your own Arty or on any OpenAI-compatible model server.**

[![Tests](https://img.shields.io/github/actions/workflow/status/drew-codes-things/ArtyCode/tests.yml?branch=main&style=flat-square&label=tests)](https://github.com/drew-codes-things/ArtyCode/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-prompt__toolkit%20%7C%20pygments-success?style=flat-square)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue?style=flat-square)](LICENSE)

[Project home](https://github.com/drew-codes-things/ArtyCode) · [Arty, the assistant it belongs to](https://github.com/drew-codes-things/Arty)

</div>

![ArtyCode in its own terminal interface: the Arty logo and the session details at the top, a request, steps with their results, a numbered diff with the edit approved, a short summary, and the footer under the input box showing the model, tokens used against the summarising point and the context left](screenshot.png)

---

## Overview

ArtyCode (the `arty` command, also `arty-cli`) is a coding assistant for the terminal on Debian (and other Linux) and Windows. You ask in plain words
("why does the login test fail?", "add a --dry-run flag"), and it looks through the project, makes the change and
runs the tests. The file tools and the shell always run on your computer. The thinking happens on any
OpenAI-compatible model server you log in to (see [Logging in](#logging-in)), or on your own
[Arty](https://github.com/drew-codes-things/Arty) brain (its own coding model unless you pick another: the first `arty/` model it marks for coding, or
`arty/bonsai2.5-27b-ptq1:latest` (Bonsai 2.5 27B) when it marks none or can't be asked quickly; this is never saved as your choice), so with
Arty your code only goes to your own server, and with any other server your code goes to that server. For Arty you
need an Arty API key, or you can approve this computer in Arty from your browser.
The brain runs its models on [ArtyEngine](https://github.com/drew-codes-things/ArtyEngine), Arty's own
model engine. ArtyCode sends its model requests only to the
brain, never to the engine directly. ArtyEngine is a separate project under its own licence, PolyForm Strict 1.0.0, not ArtyCode's
Apache 2.0.

It reads, edits and runs code with a set of [tools](docs/tools.md), and asks before it changes or runs anything
(see [Safety and permissions](#safety-and-permissions)).

## Requirements

- Python 3.11 or newer.
- Debian (or another Linux) or Windows; what has been run on each is under [Limits](#limits).
- A model server it can reach: any OpenAI-compatible server (its address ending in `/v1`, and a key if it wants one),
  a Messages API server, or a model server running on this computer. Or an
  [Arty](https://github.com/drew-codes-things/Arty) brain with either an Arty API key or the right to approve this
  computer in Arty from your browser. ArtyCode works without Arty, ArtyEngine and starfire.ai.

## Install

Python 3.11 or newer. The installers (and pipx) also fetch prompt_toolkit and Pygments, the two libraries ArtyCode needs, from PyPI.

**Debian (and other Linux), one line:**

```bash
curl -fsSL https://raw.githubusercontent.com/drew-codes-things/ArtyCode/main/install.sh | bash
```

Run that way, the installer downloads the project's newest code itself. It never asks for sudo. Or, from an ArtyCode
folder you already have,

```bash
./install.sh
```

It makes its own environment in `~/.local/share/arty-cli` (marked as its own with a `.arty-cli-install` file) and adds
`arty` and `arty-cli` to `~/.local/bin`. If something else is already called `arty` there, it is left alone and you
use `arty-cli`. `./install.sh --uninstall` removes it again and keeps your settings; it refuses to touch a folder it
didn't make. `ARTY_CLI_SOURCE` installs from another folder, a `.tar.gz`/`.zip` URL or a git URL (https only).

**Windows:** in PowerShell, from an ArtyCode folder,

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

It finds Python (the `py` launcher first), makes its own environment in `%LOCALAPPDATA%\arty-cli` and adds `arty` and
`arty-cli` to your PATH. Open a new terminal after that. `.\install.ps1 -Uninstall` removes it and keeps your
settings in `%APPDATA%\arty-cli`. The same `ARTY_CLI_SOURCE` works.

Then type `arty`. The first run asks how to log in. Without Arty, run `arty login outside` for any OpenAI-compatible
server or `arty login local` for one on this computer (see [Logging in](#logging-in)).

With [pipx](https://pipx.pypa.io) instead: `pipx install .`

### Checking the setup and updating

`arty doctor` prints a short checklist, one line each with a tick or a cross: the settings file, the brain, this
computer's key, the models, web search, the sandbox tool, a browser for screenshots, git and the terminal. It never
prints the key or any other secret. `arty update` updates a clean git checkout in place, or prints the one command
to run for any other install; `arty update --check` only reports whether a newer version is out. Neither ever uses
sudo. When a newer release is out, the chat says so in one line at the start; `arty update --skip` hides that line
for that version and `update_notice` set to `off` (or `ARTY_CLI_UPDATE_NOTICE=off`) stops the check. More in
[Checking the setup and updating](docs/checking-and-updating.md).

## Logging in

Without Arty, skip to option 3 or 4 below: `arty login outside` or `arty login local` are all a server needs.
Everything in this paragraph is only for an Arty brain. Login never asks for the brain's address: it comes from the saved settings or the environment, `ARTY_URL` for the
address on your network (`http://<AI_ADDRESS>:8081/v1`) and `ARTY_REMOTE_URL` for the address from anywhere
(`https://<your address>/v1`, with `ARTY_ACCESS_CLIENT_ID` and `ARTY_ACCESS_CLIENT_SECRET` if Cloudflare Access guards
it). When neither is known, `arty login` (and the first run) shows the lines to copy for your shell (`export` on Linux,
`$env:` and `setx` in PowerShell) and saves nothing.
Login names the address it is for and saves it with the key; the key goes to that address only (see
[Which address gets the saved key](docs/configuration.md#which-address-gets-the-saved-key)).

`arty login` (or `arty-cli login`) then offers three ways in:

1. **API key.** Paste an Arty API key.
2. **Browser login.** ArtyCode shows a short code and opens Arty in your browser. Approve it there and ArtyCode
   receives a key of its own for this computer. From outside your home network this needs the Cloudflare Access id
   and secret first. Plain `http://` is only accepted for an address on your own network; a public address has to
   use https.
3. **Another OpenAI-compatible server.** Asks for its address (ending in `/v1`, such as a starfire app key's
   `https://<starfire address>/v1`) and its key, checks the key by listing the server's models, and saves both. The
   same step is `arty-cli login outside`, which also works before Arty's address is known. The server's models show in
   `/model` as `outside/<model>` next to Arty's; choosing one sends the chat to that server with its own key (Arty's
   key is never sent there). Without an Arty login, the first of its models becomes the model. `ARTY_OUTSIDE_URL` and
   `ARTY_OUTSIDE_KEY` set the same from the environment.
4. **A model server on this computer.** `arty-cli login local` asks ports 1234, 1337, 5001, 8000, 8080 and 11434 on
   this computer for their model list (one plain request each, no key sent), lists the servers that answer
   (OpenAI-compatible or Messages API) and saves the one you pick, without a key. On a first run with no login
   ArtyCode does this by itself before showing the menu above. With only a local server saved, ArtyCode runs against
   it without an Arty brain; the context window comes from the server's model list when it gives one. ArtyCode never
   downloads a model.

Everything is saved to `~/.config/arty-cli/config.json` (`%APPDATA%\arty-cli\config.json` on Windows), readable only
by you. For Arty the home address is tried first, then the other. Before the key is sent to a plain `http://` home
address, the brain there has to prove it knows the key (it answers a random challenge at `/v1/identity` without the
key being sent; a per-device key is proved through its SHA-256), so on another network whatever happens to sit at that
address never sees it.

Environment variables, the optional limits and what the error messages mean are in
[Configuration](docs/configuration.md).

## First run

```bash
cd my-project
arty
```

Ask in plain words, for example `fix the add function in calc.py`. Each step shows as a `●` line with its result under
it, and anything that changes a file or runs a command asks first:

```
● Edit calc.py
    1  def add(a, b):
    2 -    return a - b
    2 +    return a + b
Edit calc.py? → Yes
  └ Edited calc.py +1 -1
```

Answer **y** (yes), **a** (yes, and don't ask again for this until you quit) or **n** (no, then say what Arty should
do instead). When the job is done it sums up what it changed and how it checked it. A whole example chat is in
[The terminal interface](docs/terminal-interface.md).

Other ways to start it:

```bash
cd my-project
arty                                         # chat (arty-cli works too)
arty -p "what does main.py do?"              # ask once and exit
arty -p "list the TODOs" --output-format json  # ask once, one JSON object back
arty -p "fix the build" --output-format stream-json  # one JSON line per step as it works
arty -p "fix the build" --require-green-checks  # exit 3 if a test, build or lint is left failing or unrun
arty --continue                              # carry on with the last conversation here
arty --resume <id>                           # an earlier one (/resume picks one in the chat)
arty --remote                                # chat, shared with your phone and starfire.ai (see docs/remote.md)
arty acp                                     # for editors that speak the Agent Client Protocol (see docs/editors.md)
arty --worktree=fix-login                    # chat in a git worktree on its own branch (see docs/worktrees.md)
arty serve                                   # a local HTTP API with a key, for other programs (see docs/serve.md)
```

## Most-used commands and keys

| In the chat | What it does |
|---|---|
| `@path` | Attach a file with numbered lines, as if Arty had read it (so it can edit it at once); pictures go to the model's vision |
| `@path:10-40` | Attach only those lines (`@path:10` for one; write a name with spaces or colons in quotes, `@"my file.py":10-40`), shown as a note before the request goes out. Secret files, files the project ignores and files outside it are refused. A change to them goes through the usual edit question |
| `!command` | Run a command yourself; the model sees the output |
| `/undo` | Put back the last file change Arty made (again for the one before); a file Arty created is removed. Refused if the file changed again since |
| `/redo` | Make the change you just undid again (and again for the one before it). It is a write, so your mode applies: plan mode refuses, the default mode asks, auto never asks and leaves alone what auto may not write. Refused if the file changed since the undo; any new change, or a `/rewind`, clears what could be redone |
| `/model` | A numbered list of every model downloaded on your Arty brain, with small tags such as `[vision · tools · 32K]`, then the `outside/` models of an OpenAI-compatible server when one is logged in. The current one is marked with ●. Typing `/model` already shows them all in the menu. The list is fetched once and kept for a minute |
| `/init` | Look through the project and write `ARTY.md` (notes read every session) |
| `/context` | The model, its context limit, what fills the context, and how long the last turn spent reading the prompt, writing and waiting for the first token (`not reported` where the brain doesn't say), then a slider to set the window by hand: left/right or h/l step it, PageUp/PageDown jump, Home is Auto, End is the most, Enter saves, Esc cancels |
| `/context <tokens>` or `/context auto` | Set the window without the slider (`16384` or `16k`, from 4096 up) or go back to automatic. Without a terminal `/context` only shows the numbers |
| `?` or `/help` | The commands and keys, in short groups (your own commands last) |
| `/resume` | Pick an earlier conversation and carry on with it |
| `/replay` | A timeline of the turns in this project's saved conversations and action journals, oldest first, each marked passed, failed or incomplete. `/replay 2` opens one: the command that went wrong, its exit code, the files it changed and the last passing check before it. `/replay export [number] [file] [overwrite]` writes the turns as JSON with secrets hidden, by default under ArtyCode's state folder, never over an existing file unless you add `overwrite` |
| `/mcp add` | Pick an online service (Notion, Linear, Sentry, Stripe and more) and sign in to it in your browser (a server that needs no sign-in is added without one); its tools work straight away. Also `arty mcp add <service>` |
| **Esc** | Stop the running request, keeping every step that finished, and give the prompt back so `/remote` or anything else can be typed straight away |
| **Ctrl-X** | While a request runs: end the running step and send what is queued (and typed) now. An edit, a git step or an MCP tool that may change something finishes first, in helpers too |
| **Shift+Tab** | Move on to the next mode: default, auto-edit, auto, plan, then default again |
| **Ctrl-O** or `/last` | Everything the last step with output gave back |
| **Ctrl-D** (on an empty line) or `/exit` | Leave |

Every command is in [Use](docs/usage.md#in-the-chat), and every key in
[The terminal interface](docs/terminal-interface.md).

## Safety and permissions

- The file tools and the shell run on your computer; with Arty your code only goes to your own Arty brain; with any other server it goes to that server.
- In the default mode every edit and command asks first, showing the diff or the command. Look-only commands such as
  `ls`, `cat`, `grep` and `git status` that stay inside the project run without a question.
- `--permission-mode` (or `/mode`) sets how much is asked: `default`, `auto-edit` (edits inside the project without
  asking, apart from `.arty` and `.git` folders), `auto` (never asks; on Linux every command runs in a sandbox where only the project,
  the temp folders and the project's own private caches (pip, uv, npm, cargo, Go, Gradle, Maven and others are pointed
  there) are writable, while `/`, your whole home folder, ArtyCode's own settings and the project's git hooks and
  settings are read-only, agents are out of reach, root can't be gained and nothing a command starts outlives it unless
  it is a tracked background job; a command the sandbox blocks, sudo included, is reported to the model as blocked and
  never run outside it, and the file tools change only what a sandboxed command could, leaving alone what runs later
  and ArtyCode's own settings; run a blocked
  command yourself with `!command`, or use `allow-all` to run commands outside the sandbox without questions; without
  that sandbox (Windows, macOS) every command and edit simply runs; see [Auto mode](docs/permissions.md#auto-mode)), `plan` (look and plan
  only) and `allow-all` (only for a folder you can throw away).
- Saved rules in `settings.json` or a trusted project's `.arty/settings.json` allow, ask about or forbid tools and
  commands. Deny wins over everything; otherwise the last rule that matches decides. `/permissions` lists them.
- A folder's own `ARTY.md`, `AGENTS.md` (also the ones in subfolders) and `.arty` files are left out until you say you trust that folder. Links
  among them that leave the project or lead to a secret file are never followed.
- `--sandbox` also runs every command in a sandbox (bubblewrap on Linux, an AppContainer on Windows) where secrets in
  your home folder are hidden and there is no network unless you allow it. On Linux commands and edits then work in a
  copy of the project: `/diff` shows the changes, `/apply` brings in what the diff shows (never git settings, hooks,
  links or `.arty` files) and `/discard` throws them away. The welcome and `/status` say whether it is off, on, required, or
  switched on but unable to run here.

Details: [Permissions](docs/permissions.md) and
[Checks after edits, project map and sandbox](docs/checks-and-sandbox.md).

## Documentation

The details live in [`docs/`](docs):

| Guide | What is in it |
|---|---|
| [Tools](docs/tools.md) | Every tool the model can use and whether it asks first; pictures, pages and live checks |
| [Permissions](docs/permissions.md) | Answering questions, permission modes, look-only commands, saved permission rules |
| [Use](docs/usage.md) | Starting it, JSON output for scripts, every chat command, `ARTY.md`, trusted folders, saved chats |
| [The terminal interface](docs/terminal-interface.md) | A full example chat, what each part of the screen does, every key, colours |
| [Long jobs](docs/long-jobs.md) | Jobs of many steps, the finish and tests checks, long conversations, a busy brain |
| [Checks after edits, project map and sandbox](docs/checks-and-sandbox.md) | Linting after edits, the project map, `--sandbox` |
| [Built-in working rules](docs/working-rules.md) | The engineering rules Arty works by and the `.arty/history.md` record |
| [Using it from an editor](docs/editors.md) | `arty acp` for Zed, JetBrains IDEs and VS Code: setup, what shows, how permissions stay narrow |
| [Remote control](docs/remote.md) | Following and steering a chat from the Arty apps and starfire.ai |
| [Worktrees](docs/worktrees.md) | Tasks and helpers in their own git worktrees and branches, merged back by fast-forward |
| [Local API](docs/serve.md) | `arty serve`: start sessions, stream their events and answer their questions from other programs, with a key |
| [Skills](docs/skills.md), [Helpers](docs/helpers.md), [Hooks](docs/hooks.md), [MCP servers](docs/mcp-servers.md) | Your own instructions, helpers, commands on events and extra tools, including online services you sign in to in the browser |
| [Configuration](docs/configuration.md) | Environment variables, limits and what error messages tell you |
| [Checking the setup and updating](docs/checking-and-updating.md) | `arty doctor` and `arty update` in full |
| [Arty, ArtyCode and starfire.ai](docs/arty-and-starfire.md) | How the three projects work together and how to link them |

## Limits

- On Arty, the brain runs one model on the GPU at a time, so when its coding model is not its main model, the first
  coding request after chatting with Arty (and the first chat after coding) waits while the other model loads.
- Where it has been run: Debian, the full test suite and daily use. Windows 10 22H2 in a virtual machine (Windows
  PowerShell 5.1, Python 3.12): the full test suite, `install.ps1` (a fresh install and an install over an older
  one), `arty --version`, `arty doctor`, and against a real Arty brain one-off jobs (`arty -p`) that read a file,
  edited one in auto-edit mode and ran its tests, ran PowerShell commands, ran a command in the AppContainer
  `--sandbox` (it could write in the project, and could not read or write in the user folder) and searched the web,
  plus a chat in the full-screen interface over SSH (questions answered with a letter, refused with Esc). Not run
  yet: Windows 11, Windows on ARM, a physical Windows PC, PowerShell 7 as the shell, and Windows Terminal or the
  classic console window opened directly on the machine.
- `web_fetch` does not use the `http_proxy` and `https_proxy` settings: a proxy would look the name up itself, so the
  check that the address is public could not hold.
- `screenshot` talks to the browser through its debugging port on 127.0.0.1 for the few seconds a shot takes, and a
  page opened from a file can show other files on this computer the way any local page can.
- A request sent from afar while you are typing at the prompt here clears the line you were typing.
- Signing in to an online MCP service needs it to let apps register themselves (OAuth dynamic client registration).
  GitHub's and Asana's hosted MCP servers don't, so they need a token in `headers` instead.
- The [docked terminal](docs/usage.md#the-docked-terminal) for programs that need a keyboard has been run on Linux only (macOS has the same kind of pseudo-terminal but hasn't been tried); on Windows it isn't offered yet, as the Windows pseudo-console isn't wired up.
- Not yet: editor (IDE) integration.

## Tests

```bash
python -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/python -m pytest -q tests
```

The tests run against small local stand-in servers; no API key or network is used.

## License

[Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) - see [LICENSE](LICENSE) and [NOTICE](NOTICE). You
can use, change and share ArtyCode, including commercially; if you share it or anything built from it, keep the LICENSE
and NOTICE files, which credit ArtyCode's author, and say what you changed.
