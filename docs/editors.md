# Using ArtyCode from an editor

[Back to the README](../README.md)

`arty-cli acp` makes ArtyCode an agent for editors that speak the Agent Client Protocol (ACP). The editor starts it,
talks to it in JSON over standard input and output, shows the answer as it streams, shows each file change as a
diff, and asks you before anything ArtyCode would ask about in a terminal. It targets protocol version 1.

Log in once in a terminal first (`arty-cli login`): the editor has no place to type a key, so a session that starts
without a login answers with an error that says to log in.

## Starting it

```bash
arty-cli acp                                   # asks before every change and command
arty-cli acp --auto-edit                       # file edits without asking, commands still ask
arty-cli acp --permission-mode plan            # look and plan only
arty-cli acp --model arty/qwen3:14b --sandbox  # a model, and commands in the sandbox
arty-cli acp --session-rules '[{"tool": "web_fetch", "do": "ask"}]'  # extra ask and deny rules, see below
```

You never type these yourself: you put the command and arguments in the editor's settings, as below. Nothing but
protocol messages is ever written to standard output. Notes and problems go to standard error, which editors keep in
their agent log.

## Zed

Add ArtyCode under `agent_servers` in Zed's settings (open them with the command palette: `zed: open settings`):

```json
{
  "agent_servers": {
    "ArtyCode": {
      "type": "custom",
      "command": "arty-cli",
      "args": ["acp"],
      "env": {}
    }
  }
}
```

Then open the agent panel, choose the plus menu and start a new ArtyCode thread. If `arty-cli` is not on the PATH Zed
sees, give the full path in `command`. Setting names can change between Zed releases; the three things that matter
are the command (`arty-cli`), its argument (`acp`) and that it is a custom agent.

## JetBrains IDEs

In the AI chat's agent menu choose to add a custom agent; it opens an `acp.json` file. Add the same three things:

```json
{
  "agent_servers": {
    "ArtyCode": {
      "command": "arty-cli",
      "args": ["acp"],
      "env": {}
    }
  }
}
```

Save it, and ArtyCode appears in the agent list. Use the full path to `arty-cli` if the IDE does not inherit your
shell's PATH.

## VS Code

ArtyCode has its own VS Code extension, Arty for VS Code, so no third-party ACP extension is needed. It starts
`arty-cli acp` itself, shows the chat in a side panel, opens each proposed file change as a diff in the editor, and
asks the permission questions in VS Code (closing one counts as no). It installs from a `.vsix` file; there is no
store listing.

```bash
python3 editors/vscode/package_vsix.py       # writes editors/vscode/Arty-for-VS-Code.vsix
code --install-extension editors/vscode/Arty-for-VS-Code.vsix
```

Log in once in a terminal first (`arty-cli login`). The settings are `arty.cliPath` (default `arty-cli`) and
`arty.extraArgs` (such as `--auto-edit`), both read from your user settings only. A bare name is looked up only in
absolute PATH folders, and on Windows the default finds `arty-cli.exe` in the install folder rather than the `.cmd` shim; see [editors/vscode/README.md](../editors/vscode/README.md).

Another editor, or VS Code with a different ACP client extension, works the same way as the ones above: add ArtyCode
as a custom agent whose command is `arty-cli` with the argument `acp`, over standard input and output.

## What the editor sees

| In the editor | In ArtyCode |
|---|---|
| The answer, as it streams | The model's text |
| Thoughts | What the model streams as its reasoning, where the model sends any |
| A tool call with a title, kind (read, edit, execute, search, fetch) and the files it touches | Each tool the model uses, with its status: pending, in progress, completed or failed |
| A diff on an edit | The change a write or edit is about to make, shown before you answer |
| The plan | The checklist ArtyCode keeps with `todo_write` |
| Stop | The same path as Esc while the model works or a tool runs: the running step stops, what finished is kept and the turn ends as cancelled. Stopping while a question is open answers it as no. The checks that follow a turn are not cut short |
| Loading an earlier thread | `--resume`: a saved conversation of the same project folder, replayed into the thread |

## Permissions

ArtyCode decides whether a step needs asking exactly as it does in a terminal: its permission mode, your deny, allow
and ask rules, the protected folders, the sandbox. The editor is only the place the question appears. Each question is
an ACP permission request with two choices, **Allow** (this once) and **Reject**. Choosing Reject, closing the
question, or stopping the turn all count as no.

The editor can never widen what the session allows:

- The mode you start with (`--permission-mode`, or `--auto-edit`) is the most the session can ever do. The editor's
  mode picker lists that mode and the narrower ones, and asking for a wider one is refused.
- There is no "always allow" and no "save as a rule" choice, so a click cannot turn into a lasting permission. Start
  with `--auto-edit` if you want edits without asking.
- In plan mode nothing changes. A plan can be approved from the editor only if the session started wider than plan
  mode, and approving it only returns to the default mode, which still asks.
- A thread started in `auto` or `allow-all` behaves as those modes do in a terminal; start them only where you would
  start them there.

### Extra rules for one session

The program that starts `arty-cli acp` can add ask and deny rules for the sessions of that process with
`--session-rules`. Its value is a JSON list of rules written exactly like `permissions.rules` in `settings.json` (see
[Permission rules](permissions.md#permission-rules)):

```json
[
  {"tool": "run_command", "match": "git push:*", "do": "deny"},
  {"tool": "write_file", "path": "secrets/", "do": "deny"},
  {"tool": "run_command", "do": "ask"}
]
```

These rules only tighten what the saved settings allow:

- A deny rule, saved or given here, always wins, in every mode.
- An ask rule given here is read after every saved rule, so it beats a saved allow. It never lifts a saved deny. In a
  session started in `auto`, which never asks, it refuses, as a saved ask rule does.
- An allow rule is refused, and nothing given here is written to any file.

Every new and loaded thread of the process gets them. The option can be given more than once and all the lists count.
When a rule can't be read (JSON that isn't valid, an unknown key, a key given twice, an empty pattern, `allow`), no thread opens: `session/new`
and `session/load` answer with an invalid params error that names the entry and what is wrong with it. As with saved
rules, a tool name that no tool has is not an error. Pass the value as one argument, without a shell. On Windows start
`arty-cli.exe` itself, since a `.cmd` file changes quotes.

### What the editor is sent

Titles, text and tool output sent to the editor have terminal control codes removed and secrets hidden, as in the
terminal. Diffs are your own files, so they are sent in full, except that control characters, zero-width and
invisible characters, soft hyphens, direction-changing characters and tag characters in them are shown as `\xNN`,
`\uNNNN` or `\UNNNNNNNN` escapes. A backslash that is followed by what looks like an escape (another backslash,
`x`, `u` or `U` with hex digits, or a hidden character) is doubled, so text that spells an escape never reads the same
as the character it spells. A Windows line ending is not shown.

A title is a readable summary: it has secrets hidden and can be shortened (ending in an ellipsis), and long previews
end in `(cut)` or `(diff cut)`. So a permission request about a tool call also carries exactly what a yes would run, in
`toolCall._meta.arty.request`:

| `type` | Fields beside `tool` (the tool's name) |
|---|---|
| `command` | `command`, the text given to the shell (PowerShell on Windows, bash elsewhere); `cwd`, the folder it runs in; `background`, true when it is started and left running |
| `edit` | `path`; `oldText`, the whole file now, or null for a new file; `newText`, the whole file after |
| `tool` | `arguments`, for every other tool (for text typed into a terminal only the new text; the title has the whole line) |

It is worked out when the question is asked, so an edit that follows another in the same step starts from the file as it
then is, and a question from a helper names the helper's own call. `exact` is true when everything is there, unchanged.
When it is false, `reason` says why: the request would take more than 2 MiB (then the command, texts or arguments are left
out, never cut), the edit can't be worked out, or it holds characters JSON can't carry. A client should then say that it
can't show the whole request. A number JSON has no way to write (NaN or an infinity) is sent as text, and then `exact` is
false.

What was shown is what runs. The folder of a command is worked out once, before the question: if a link on the way to it
is pointed elsewhere while the question is open, the command still runs in the folder shown, and if that folder itself was
moved or replaced, the command is refused. An edit is refused when its file changed after the question was asked. So is an edit that could not be worked out when the question was asked, also when it would fit by then. Unlike the title and `rawInput`, these fields are raw: secrets in a command are not hidden,
and control and direction-changing characters are not marked. Mark them before showing the text, and don't log it. A
question that is not about a call (keep or put back a change, approve a plan) has no `request`.

When the editor stops reading or the process is told to end, the open sessions are still closed, each message the
agent sends while ending is given a short deadline, and the exit status is 128 plus the signal number. A command a
session was running is stopped.

## MCP servers from the editor

When the editor lists `mcpServers` in a new or loaded thread, ArtyCode starts them for that thread, next to the ones
in its own settings, and offers their tools to the model the same way. Two kinds are supported:

- A command (stdio) server: `name`, `command`, `args` and `env` as a list of `name` and `value` pairs. The program is
  started in the thread's folder with your environment plus those `env` pairs.
- An `http` server: `name`, `url` and `headers` as a list of `name` and `value` pairs. Redirects are not followed, so
  the headers never go to another address. The agent advertises `http` and not `sse`; an `sse` entry is refused.

A tool from one of these servers is named `mcp__<name>__<tool>`, exactly as for the servers in your settings, and
follows the same permission rules: your deny rules refuse it, `auto` and `allow-all` ask only where one of your own
ask rules says so, and in the other modes the first use of a server asks through the editor. After that a tool marked
read-only runs, and any other tool asks before each use unless you chose always or a rule allows it. Plan mode refuses
tools that are not marked read-only.

Checks, all answered with an invalid params error (and nothing is opened) when they fail:

- `mcpServers` must be a list of objects, each with a name of 1 to 40 characters.
- `command` must be a non-empty text, `args` a list of texts, and `env` or `headers` a list of pairs whose names are
  non-empty texts (an `env` name cannot hold `=`) and whose values are texts. No text may hold a NUL character.
- `type` is `stdio` (the default when it is missing), `http` or `sse`; `http` needs an `http://` or `https://` url.
- Two entries with the same name, or names that become the same tool names once symbols other than letters, digits,
  dashes and underscores are replaced (`a b` and `a_b`), are refused.
- Header names must be valid HTTP names, and header values must be printable latin-1 text. A refused header, `env`
  or `args` value is not repeated in the error. Other notes can still show what a server was given: a server that
  can't be reached is named with its url, and a server that stops shows the last line it wrote, so keep secrets in
  headers or `env` rather than in the url, and use servers that don't print them.

Names: a server from the editor wins over a server of the same name in your settings or in the project's
`.arty/mcp.json`, for that thread only. The one from your settings is not started for the thread, a note says so, and
other threads still have it. Names are not
prefixed, so use a name that is not one of your own if you want both.

A server that cannot start (a missing program, no answer in time, a bad address) is not an error for the thread: a
message in the thread says which one failed and why, and the thread works without it and with the others.

Loading a thread that is already open keeps it as it is; the list is checked but not applied. Closing a thread, using
it up when a ninth is opened, the editor closing the connection and a terminate or hang-up signal all stop the
thread's servers.

## What it does not do

- The editor's own file and terminal features (reading unsaved buffers, running commands in the editor's terminal)
  are not used, even when the editor offers them. ArtyCode's own tools do the reading, editing and running, because
  those are the ones that follow your sandbox, rules and undo history. Unsaved changes in the editor are therefore not
  seen: save before asking.
- Slash commands, `!command` and `# note` are not read in an editor prompt; the whole prompt is a request. Use the
  terminal for `/undo`, `/rewind` and the like.
- Pictures and audio in a prompt are not sent on. Text, linked files inside the project (taken as `@file`) and
  attached text are.
- At most 8 threads stay open at once; opening a ninth closes the one used least recently (never one that is working or asking a question). Closing a thread (the editor's close, a
  closed connection, or the process being ended; closing a busy thread stops its work first) stops its background jobs and MCP servers and, for changes made
  while it ran in the background, puts them back rather than asking.
- One prompt runs at a time; a second one, in the same or another thread, waits for the first to finish.
- Messages above 8 MiB, JSON that cannot be read and unknown methods get a proper error back and the connection carries
  on. When the editor closes the connection, a running step is stopped and ArtyCode exits.
