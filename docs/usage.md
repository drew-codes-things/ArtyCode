# Use

[Back to the README](../README.md)

## Starting it

```bash
cd my-project
arty                                         # chat (arty-cli works too)
arty -p "what does main.py do?"              # ask once and exit
arty -p "list the TODOs" --output-format json  # ask once, one JSON object back
arty -p "fix the build" --output-format stream-json  # one JSON line per step as it works
arty --continue                              # carry on with the last conversation here
arty --resume <id>                           # an earlier one (/resume picks one in the chat)
arty --remote                                # chat, shared with your phone and starfire.ai (see Remote control)
arty acp                                     # serve an editor over the Agent Client Protocol (see Using it from an editor)
arty --worktree=fix-login                    # chat in a git worktree on its own branch (see Worktrees)
arty --sandbox                               # commands in a sandbox, work in a copy you /diff and /apply
arty --sandbox -p "fix the build" --review-result apply  # bring the copy's changes in when the answer finished
arty serve                                   # a local HTTP API for other programs (see Local API)
```

## Output for scripts

`--output-format json` prints nothing while it works and then one line:
`{"type": "result", "is_error": false, "result": "...", "session_id": "...", "model": "..."}`.
The exit code is 1 when the request failed.

`--output-format stream-json` prints one JSON object per line as the work happens, for scripts that want to follow
along:

| `type` | When | Fields |
|---|---|---|
| `system` | first, once | `subtype: "init"`, `session_id`, `model`, `cwd`, `permission_mode`, `tools` |
| `text` | each piece of the model's answer as it arrives | `text` |
| `tool_use` | the model calls a tool | `id`, `name`, `input` |
| `tool_result` | the tool has finished | `tool_use_id`, `name`, `content`, `is_error` |
| `result` | last, once | the same fields as `json` above |

Notes and questions still go to standard error, so standard output is only the JSON lines.

With the sandbox working in a copy, `--review-result diff` prints the copy's changes after the answer and
`--review-result apply` brings them into the project when the answer finished; the exit code is 1 when the apply was
refused, and with `json` or `stream-json` the result object carries `review_result` and `review` (the diff or what
was applied) instead.

Programs that want a session to keep going, send it more requests and answer its questions can use the
[local API](serve.md) instead: `arty serve` streams the same events over HTTP.

## In the chat

| In the chat | What it does |
|---|---|
| `@path` | Attach a file with numbered lines, as if Arty had read it (so it can edit it at once); pictures go to the model's vision |
| `# note` | Add a line to this project's `ARTY.md`; the model is told at once |
| `!command` | Run a command yourself; the model sees the output |
| `line \` | Carry on typing on the next line |
| `/undo` | Put back the last file change Arty made (again for the one before); a file Arty created is removed. Refused if the file changed again since |
| `/redo` | Make the change you just undid again (and again for the one before it). It is a write, so your mode applies: plan mode refuses, the default mode asks, auto never asks and leaves alone what auto may not write. Refused if the file changed since the undo; any new change, or a `/rewind`, clears what could be redone |
| `/rewind` | A numbered list of your requests since ArtyCode started (or since `/clear` or a summary), with how many file changes going back would undo. `/rewind 2` drops request 2 and everything after it from the conversation and puts back the files Arty changed since, newest first, using `/undo`'s snapshots; a file you changed yourself since is left alone and the rewind of files stops there |
| `/replay` | A timeline of the turns in this project's saved conversations, joined with their action journals (the receipt files), oldest first, the newest 300 at most. Each is marked `passed`, `failed` (the last run of a test command failed, or a file change failed and was not repeated successfully, or a command that changes things failed and was not repeated successfully) or `incomplete`. Commands that only look (`grep`, `ls`, `test`) never fail a turn. `/replay 2` opens turn 2: the failing command, its exit code, the changed files (finished changes only) and the last passing check before it (or that there was none). In the terminal interface `/replay` offers the turns as a picker. Steps that were cleared, compacted or rewound out of the conversation show as an earlier turn whose request is no longer there; a step that changed a file and then lost its answer before the conversation was saved still shows, marked incomplete, with no request text, and the file on disk is compared with the journal's fingerprints (matches the change, as before, matches neither, or can't be checked when its name was hidden). No exit code is shown when none was recorded; a result that was pruned to save room is read from its stub. `/replay export [number] [file] [overwrite]` writes the turns as JSON (a private file). With no file it goes to ArtyCode's state folder, under `replays/`, outside the project. A relative name is relative to the project folder, an existing file is never replaced unless the line ends with the word `overwrite`, and folders it has to create are private to you. Paths are written relative to the project (or `~/`). Secrets are hidden with the receipt scrubber (keys, tokens, passwords, private key blocks, `.netrc` and HTML password fields, `code=` and token-as-user web addresses) plus every `NAME=value` assignment. Read the file before you share it, as other shapes may get through. It only reads what ArtyCode already stored |
| `/model` | A numbered list of every model downloaded on your Arty brain. The current one is marked with ●. Each model has small tags after it for what it can do and how much it can read at once, for example `[vision · tools · 32K]` (a tag is left out when the brain doesn't say). Typing `/model` already shows them all in the menu. The list is fetched once and kept for a minute |
| `/model <number or name>` | Switch to that model (`/model 3`, `/model arty/qwen2.5:72b`). Remembered for next time |
| `/init` | Look through the project and write `ARTY.md` (notes read every session) |
| `/worktree`, `/worktree new [name]`, `/worktree open <name>`, `/worktree finish [name]` | List this repository's ArtyCode worktrees, start a task in a new one on its own branch, carry on in one, or merge one back by fast-forward (or keep its branch) and remove its folder after you say yes ([Worktrees](worktrees.md)) |
| `/diff`, `/apply`, `/discard` | With the sandbox working in a copy of the project: show what the copy changed, bring those changes into your folder after you say yes (everything the diff shows, so read it; refused when a file it touches has unsaved changes there or the copy changed since it was shown; git settings, hooks, links and `.arty` files are never applied, only listed), or throw them away and start the copy again ([Working in a copy](checks-and-sandbox.md#working-in-a-copy-review-then-apply)) |
| `/review` | Review the uncommitted changes. If the project has a `REVIEW.md` on its default branch (`origin/HEAD`, or `main` or `master`), it is read from there, not from your working folder, so the change being reviewed can't rewrite its own checklist; the review says which branch and commit it came from. Only in a trusted folder; with no `REVIEW.md` it works as before |
| `/context` | Why a turn was slow, in numbers: the model and what it can do, the context limit (and where that number came from: your settings, a model profile in `model_overrides` (yours or the project's), the model's own server, the brain, or ArtyEngine, which says whether it was asked for, set for the model, or worked out from the free memory), roughly how many tokens go to the instructions, the tool list and the conversation, the room kept for the reply, and for the last turn the tokens the brain had already cached against the new ones it read, the time spent reading the prompt, the time spent writing, the time to the first token and the total. Anything the brain doesn't report says `not reported`; nothing is guessed. It also lists the rule files in use. In a terminal it then opens a slider for the window: left/right or `h`/`l` move between the steps (4096, 6144, 8192, 12288 and so on up to the most the model reports, or 131072 when it reports nothing; a larger window saved earlier is shown as it is and brought down to that most when you save), PageUp and PageDown jump four steps, Home is `Auto` (the setting is cleared and the number above applies), End is the most, Enter saves it as `context_tokens` and Esc leaves it as it was. `/context 16384`, `/context 16k` and `/context auto` do the same without the slider (a number above the window the model reports is set to that window, and a note says so; only plain digits are read), and without a terminal `/context` only shows the numbers. A window set this way is also asked of ArtyEngine as `num_ctx` in each request, where the server decides whether to honour it |
| `/compact` | Hand the older conversation off now (also done automatically when it reaches the room before a summary, at 80% of it on a window of 32,768 tokens or more, see [long jobs](long-jobs.md#handoff-notes-and-transcripts)). The model writes a note with the goal, decisions made, the state of the files touched, what is next, open questions and the commands that verify the work, from the conversation and from ArtyCode's own record of the files changed and the tool results. The newest requests stay word for word, one line says how much was freed and where the full transcript went |
| `/transcripts <text>` | Search the saved transcripts of conversations that were handed off in this project. Every word must appear, case does not matter; each match is a short excerpt with the transcript and turn number |
| `/mcp`, `/skills`, `/helpers`, `/hooks` | What's set up of each ([MCP servers](mcp-servers.md), [skills](skills.md), [helpers](helpers.md), [hooks](hooks.md)); `/mcp` also shows whether each server is connected and how many tools it has, or needs you to sign in again |
| `/mcp add [service]`, `/mcp login <name>`, `/mcp remove <name>` | Pick an online service from a lettered list and sign in to it in the browser (or add it with no sign-in if it needs none); sign in again; or remove it ([MCP servers](mcp-servers.md#online-services-you-sign-in-to)) |
| `/remote`, `/remote name <new name>`, `/remote off` | Share this chat with the Arty apps and starfire.ai, rename it there, or stop sharing ([Remote control](remote.md)) |
| `/rules`, `/rules on`, `/rules tell-only`, `/rules off` | Show or change the built-in working rules for this session ([Built-in working rules](working-rules.md)) |
| `?` or `/help` | The commands and keys, in short groups (your own commands last) |
| `/last` (or Ctrl-O in the interface) | Everything the last step with output gave back, where only a few lines were shown |
| `/mode`, `/plan`, `/status`, `/todos`, `/memory`, `/resume`, `/clear`, `/exit` | The rest. `/status` includes a Sandbox line, and `/memory` lists the `ARTY.md` and `AGENTS.md` files in use and where each applies |

## Project notes, trusted folders and saved conversations

`ARTY.md` in the project and in the config folder (notes for every project) are added to what the model is told, and so
is a project's `AGENTS.md` (the shared file other coding tools read), after `ARTY.md` when both are there. The
first time you start ArtyCode in a folder that has its own `ARTY.md` or `AGENTS.md`, `.arty/commands`, `.arty/skills`,
`.arty/settings.json` (hooks and permission rules) or `.arty/mcp.json`, it asks whether you trust that folder (a cloned
repo could put instructions or programs there); until you say yes, they are left out. If `.arty/settings.json` or
`.arty/mcp.json` change later (a pull, a branch switch), it asks again. Adding a `# note` never trusts a folder.
A subfolder can have its own `ARTY.md` or `AGENTS.md` too. Its notes join the conversation once the work touches a file in that folder (a file read, changed, created or attached with `@`, or a folder listed or searched), together with the notes of the folders between it and the project, shallowest first. A sibling folder's notes stay out until you work there, and a file that is reached twice (a link to another note file, or the same path) is read once. A link that points outside the project is ignored. These nested notes follow the same trust as the project's own notes, and a folder that only has nested notes is asked about too. They are only followed in a folder you said yes to, and only the ones that were there when the session started: a note that appears later (a clone, a pull, an unpacked archive) or changes is left out, with a line saying so, and the next time ArtyCode starts there it lists the new or changed files and asks whether to follow them. Each time one is followed, a line says which. Folders that start with a dot, `node_modules`, virtual environments and folders with their own `.git` are never searched for notes, and a folder tree too big to search is asked about instead of trusted. Only the names `ARTY.md` and `AGENTS.md` are read. `/clear` and a summary drop them again until you work in that folder next.
Your own prompts go in `.arty/commands/<name>.md` (or `commands/` in the config folder) and run as `/<name> words`,
with `$ARGUMENTS` replaced by the words. Conversations are saved per project in the config folder's `sessions/`, after every step (so a crash or a closed terminal loses at most the step in progress), with the checklist and the last 20 `/undo` steps. `/resume` picks one from a list in the interface (or `/resume <id>` at the plain prompt) and carries on with it in place; a resumed conversation gets today's system prompt, notes and rules. Steps that change something also leave a receipt, so a conversation that was cut off mid-step says on resume which changes may or may not have happened (see [Long jobs](long-jobs.md)).
While it works, a dim status line says what it is doing, for how long the request has been going, how many tokens the
model has written so far and how to stop it: `• Thinking… (1m 05s · ↓ 1.2k tokens · esc to interrupt)` while it waits
for the model, `• Run npm install (2m 10s · ...)` while a step runs. It is wiped as soon as the answer or a step
appears, and a dim `✻ Thought for 12s` line takes its place when the model took a second or more before its answer
or step (if the brain streams its reasoning apart from the answer, that counts towards the tokens; it is never
printed). All of this is only when both output and errors go to a terminal, so piped and `-p` output stays plain.
On a terminal the answer, notes and steps wrap between words at the window's width, with a word that would run past
the edge moved to the next line; code blocks, diffs and the output of `!commands` are left as written. When a request that
took steps ends, one line says how long it worked, how many steps it took and how many tokens the model wrote.
Esc stops the current request (so does Ctrl-C at the plain prompt) in every state: while a reply streams, a command and its child processes run, a slow request waits or a many-step turn loops, and the prompt comes straight back with the conversation intact, so `/remote` or anything else can be typed next. A chat at a terminal takes Ctrl-C back even when ArtyCode was started with it ignored (by `nohup` or a launcher), so Esc still works; a `-p` run, or one without a terminal, leaves it as it found it, so the commands of a script started in the background with `&` are not stopped by a Ctrl-C at that terminal. It stops helpers too (what it already changed or ran, MCP calls too, stays noted
in the conversation); a question waiting for your answer reads keys normally. Ctrl-D leaves.

## What could this break, and one search for code

Two read-only tools let the model check a change before it makes it and find code without guessing the exact word. They
are offered once the project has 25 or more source files (a tiny project is better served by `search`). Both
work from the same cached project map as the map at the start of a conversation (the config folder's `repomap/`), which
now also keeps, for every function, class and method, where it is defined and who calls it. Only files whose size or
modification time changed are read again, so after the first build an answer takes well under a second on a project like
ArtyCode itself. The first build reads at most 10 seconds' worth of files; if the project is bigger the answer says the
index is partly built and the next call carries on. Only the first 3,000 source files are indexed, and the answer says so when the project has more. With `"repoMap": false`
(or in a helper's folder with no map) the tools still work from a map kept in memory for the session, which carries on
building between calls, but nothing is saved to disk.

- `impact` takes a function or method name (`Class.method` works), a `file:line`, or a file. For a name or `file:line`
  it lists who calls it with `file:line` and the calling function, then who calls those, up to `depth` levels (2 by
  default, 4 at most), about 60 lines at most. Tests are marked `[test]`, and the end of the answer lists every test
  that reaches the symbol through calls (up to 6 levels; ambiguous callers are not followed, and the answer says when that
  may have hidden a test), or says that none does. For a file it lists each definition in
  it that other files use, with a few of the places. A function passed around as a value (a handler table, a callback)
  is listed as `(referenced, not called)`; that includes `self.method` handed over inside its own class (a callback, a thread target), and a method inherited from a base class or mixin (matched by class name, so marked `[likely]`), but not a method
  handed over as some other object's attribute.
- `search_code` takes words, an identifier or a regular expression, and optionally `path` (a folder inside the project)
  and `glob`. The answer has three parts: definitions named exactly that, exact matching lines (up to 25), and
  definitions related by meaning (up to 12). The first line says how meaning was matched. ArtyCode has no embedding
  model of its own, so it ranks with a local lexical method (BM25 over the words in names, paths and docstrings, with
  `camelCase` and `snake_case` split into words); the line says so, and says it again if that ever changes.

How sure an answer is: Python is read with its real parser, so a call it can resolve (a function defined in the same
file, a name imported from a file in the project, `self.method()` inside its own class) is shown as is. A call it can
only match by name is marked `[likely]` when one definition has that name or the receiver's name points at one class,
and `[ambiguous: N candidates]` when several do; ambiguous callers are not followed further. JavaScript, TypeScript, Go,
Rust, Java, C#, Kotlin and Ruby are read with patterns, so every caller there is matched by name and the answer says
approximate. Any answer ends with "Approximate" and the reason when it applies: names matched without a type, a
language read with patterns, or files that make dynamic calls (`getattr` with a computed name, `eval`, an import by
name) that cannot be followed, which it names.

Neither tool reads files that `.gitignore` files in the project exclude (read in a simplified way: patterns, `!`
exceptions and folder rules, but not `.git/info/exclude` or your global ignore file), the `.arty` folder, or files with
secret-looking names (the sandbox's list of secret files and folders, such as `.netrc`, `.git-credentials`, `.vault-token`,
`token.txt`, `service-account.json`, `*.pem`, `*.key`, plus `.env*`, `id_rsa*`, `credentials*` and `secrets.*`). `search_code`
refuses a folder outside the project and a `path` that is itself ignored or secret. Neither asks first in any permission mode, and a deny rule on `search_code`'s
`path` applies as it does for `search`.
