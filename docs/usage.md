# Use

[Back to the README](../README.md)

## Starting it

```bash
cd my-project
arty                                         # chat (arty-cli works too)
arty -p "what does main.py do?"              # ask once and exit
arty -p "list the TODOs" --output-format json  # ask once, one JSON object back
arty -p "fix the build" --output-format stream-json  # one JSON line per step as it works
arty -p "add a retry" --plan-then-build      # plan it, save the plan, build it in a fresh conversation (see Plan, then a fresh build)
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
`{"type": "result", "is_error": false, "result": "...", "session_id": "...", "model": "...", "checks": [...],
"checks_green": true}`.
The exit code is 1 when the request failed.

`checks` lists the tests, builds and lints the work relied on (see the done contract in
[Built-in working rules](working-rules.md)), each as `{"command", "kind", "state"}` with `kind` `test`, `build` or
`lint`, `state` `passed`, `failed`, `unrun` (it has not run since the last change) or `could_not_run`, plus `cwd`
when it ran in a project subfolder and `summary` when it failed. `checks_green` is false when any listed check is not
`passed`, whether or not the request changed files. When a request that changed files ends with a check failing or
unrun, `result` starts with `Not done:`, unless the report's Outcome is PARTIAL, BLOCKED or UNVERIFIED, which is left
as written (`checks_green` stays false). Add `--require-green-checks` to exit with code 3 when `checks_green` is false
(any `-p` format); without it the exit code is as above.

`--output-format stream-json` prints one JSON object per line as the work happens, for scripts that want to follow
along:

| `type` | When | Fields |
|---|---|---|
| `system` | first, once | `subtype: "init"`, `session_id`, `model`, `cwd`, `permission_mode`, `tools` |
| `text` | each piece of the model's answer as it arrives | `text` |
| `tool_use` | the model calls a tool | `id`, `name`, `input` |
| `tool_result` | the tool has finished | `tool_use_id`, `name`, `content`, `is_error` |
| `result` | last, once | the same fields as `json` above, including `checks` and `checks_green` |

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
| `@path` | Attach a file with numbered lines, as if Arty had read it (so it can edit it at once); pictures go to the model's vision. A link that leads to a secret file is not attached |
| `@path:10-40` | Attach only those lines (`@path:10` for one; write a name with spaces or colons in quotes, `@"my file.py":10-40`), shown as a note before the request goes out. Secret files, files the project ignores and files outside it are refused. A change to them goes through the usual edit question |
| `# note` | Add a line to this project's `ARTY.md`; the model is told at once |
| `!command` | Run a command yourself; the model sees the output |
| `line \` | Carry on typing on the next line |
| `/undo` | Put back the last file change Arty made (again for the one before); a file Arty created is removed. Refused if the file changed again since. `/undo turn` puts back every file the last request changed with Arty's file tools in one go, skipping (and naming) any you changed yourself since, and listing files only a command changed, which it can't put back; `/redo` brings them back one at a time. A request that ends with a check that passed before it failing again on a re-run (and not reported as PARTIAL, BLOCKED or UNVERIFIED) gets the same put-back by itself: auto mode on its own (all or nothing), other modes after one question, plan mode never, one-shot runs (`-p`) never; `auto_revert` turns it off. `/undo turn back` restores the latest put-back, even after later edits, `/rewind` or `/resume`, see [Built-in working rules](working-rules.md) |
| `/redo` | Make the change you just undid again (and again for the one before it). It is a write, so your mode applies: plan mode refuses, the default mode asks, auto never asks and leaves alone what auto may not write. Refused if the file changed since the undo; any new change, or a `/rewind`, clears what could be redone |
| `/rewind` | A numbered list of your requests since ArtyCode started (or since `/clear` or a summary), with how many file changes going back would undo. `/rewind 2` drops request 2 and everything after it from the conversation and puts back the files Arty changed since, newest first, using `/undo`'s snapshots; a file you changed yourself since is left alone and the rewind of files stops there |
| `/replay` | A timeline of the turns in this project's saved conversations, joined with their action journals (the receipt files), oldest first, the newest 300 at most. Each is marked `passed`, `failed` (the last run of a test command failed, or a file change failed and was not repeated successfully, or a command that changes things failed and was not repeated successfully) or `incomplete`. Commands that only look (`grep`, `ls`, `test`) never fail a turn. `/replay 2` opens turn 2: the failing command, its exit code, the changed files (finished changes only) and the last passing check before it (or that there was none). In the terminal interface `/replay` offers the turns as a picker. Steps that were cleared, compacted or rewound out of the conversation show as an earlier turn whose request is no longer there; a step that changed a file and then lost its answer before the conversation was saved still shows, marked incomplete, with no request text, and the file on disk is compared with the journal's fingerprints (matches the change, as before, matches neither, or can't be checked when its name was hidden). No exit code is shown when none was recorded; a result that was pruned to save room is read from its stub. `/replay export [number] [file] [overwrite]` writes the turns as JSON (a private file). With no file it goes to ArtyCode's state folder, under `replays/`, outside the project. A relative name is relative to the project folder, an existing file is never replaced unless the line ends with the word `overwrite`, and folders it has to create are private to you. Paths are written relative to the project (or `~/`). Secrets are hidden with the receipt scrubber (keys, tokens, passwords, private key blocks, `.netrc` and HTML password fields, `code=` and token-as-user web addresses) plus every `NAME=value` assignment. Read the file before you share it, as other shapes may get through. It only reads what ArtyCode already stored |
| `/model` | A numbered list of every model downloaded on your Arty brain. The current one is marked with ●. Each model has small tags after it for what it can do and how much it can read at once, for example `[vision · tools · 32K]` (a tag is left out when the brain doesn't say). Typing `/model` already shows them all in the menu. The list is fetched once and kept for a minute |
| `/model <number or name>` | Switch to that model (`/model 3`, `/model arty/qwen2.5:72b`). Remembered for next time |
| `/init` | Look through the project and write `ARTY.md` (notes read every session) |
| `/worktree`, `/worktree new [name]`, `/worktree open <name>`, `/worktree finish [name]` | List this repository's ArtyCode worktrees, start a task in a new one on its own branch, carry on in one, or merge one back by fast-forward (or keep its branch) and remove its folder after you say yes ([Worktrees](worktrees.md)) |
| `/pr`, `/pr open [title]`, `/pr checks [seconds]`, `/pr comments`, `/pr tasks` | The GitHub pull request of the branch you are on, through the `gh` CLI ([Pull requests](#pull-requests)): where it stands, push the branch and open it (or, in your own repository, commit the work and open nothing), CI results, review comments, and review comments as checklist items |
| `/diff`, `/apply`, `/discard` | With the sandbox working in a copy of the project: show what the copy changed, bring those changes into your folder after you say yes (everything the diff shows, so read it; refused when a file it touches has unsaved changes there or the copy changed since it was shown; git settings, hooks, links and `.arty` files are never applied, only listed), or throw them away and start the copy again ([Working in a copy](checks-and-sandbox.md#working-in-a-copy-review-then-apply)) |
| `/review` | Review the uncommitted changes. If the project has a `REVIEW.md` on its default branch (`origin/HEAD`, or `main` or `master`), it is read from there, not from your working folder, so the change being reviewed can't rewrite its own checklist; the review says which branch and commit it came from. Only in a trusted folder; with no `REVIEW.md` it works as before |
| `/context` | Why a turn was slow, in numbers: the model and what it can do, the context limit (and where that number came from: your settings, a model profile in `model_overrides` (yours or the project's), the model's own server, the brain, or ArtyEngine, which says whether it was asked for, set for the model, or worked out from the free memory), roughly how many tokens go to the instructions, the tool list and the conversation, the room kept for the reply, and for the last turn the tokens the brain had already cached against the new ones it read, the time spent reading the prompt, the time spent writing, the time to the first token and the total. Anything the brain doesn't report says `not reported`; nothing is guessed. It also lists the rule files in use. In a terminal it then opens a slider for the window: left/right or `h`/`l` move between the steps (4096, 6144, 8192, 12288 and so on up to the most the model reports, or 131072 when it reports nothing; a larger window saved earlier is shown as it is and brought down to that most when you save), PageUp and PageDown jump four steps, Home is `Auto` (the setting is cleared and the number above applies), End is the most, Enter saves it as `context_tokens` and Esc leaves it as it was. `/context 16384`, `/context 16k` and `/context auto` do the same without the slider (a number above the window the model reports is set to that window, and a note says so; only plain digits are read), and without a terminal `/context` only shows the numbers. A window set this way is also asked of ArtyEngine as `num_ctx` in each request, where the server decides whether to honour it |
| `/compact` | Hand the older conversation off now (also done automatically when it reaches the room before a summary, at 80% of it on a window of 32,768 tokens or more, see [long jobs](long-jobs.md#handoff-notes-and-transcripts)). The model writes a note with the goal, decisions made, the state of the files touched, what is next, open questions and the commands that verify the work, from the conversation and from ArtyCode's own record of the files changed and the tool results. The newest requests stay word for word, one line says how much was freed and where the full transcript went |
| `/transcripts <text>` | Search the saved transcripts of conversations that were handed off in this project. Every word must appear, case does not matter; each match is a short excerpt with the transcript and turn number |
| `/mcp`, `/skills`, `/helpers`, `/hooks` | What's set up of each ([MCP servers](mcp-servers.md), [skills](skills.md), [helpers](helpers.md), [hooks](hooks.md)); `/mcp` also shows whether each server is connected and how many tools it has, or needs you to sign in again |
| `/mcp add [service]`, `/mcp login <name>`, `/mcp remove <name>` | Pick an online service from a lettered list and sign in to it in the browser (or add it with no sign-in if it needs none); sign in again; or remove it ([MCP servers](mcp-servers.md#online-services-you-sign-in-to)) |
| `/remote`, `/remote name <new name>`, `/remote off` | Share this chat with the Arty apps and starfire.ai, rename it there, or stop sharing ([Remote control](remote.md)) |
| `/rules`, `/rules on`, `/rules tell-only`, `/rules off` | Show or change the built-in working rules for this session ([Built-in working rules](working-rules.md)) |
| `/learned`, `/learned forget <number>`, `/learned forget all` | List the short facts ArtyCode has learned about this repo, or forget one or all of them ([Learned facts](#learned-facts-about-each-repo)) |
| `?` or `/help` | The commands and keys, in short groups (your own commands last) |
| `/last` (or Ctrl-O in the interface) | Everything the last step with output gave back, where only a few lines were shown |
| `/plan`, `/plan save`, `/plan build [id]`, `/plan list`, `/plan models`, `/plan model <name\|off>`, `/plan build-model <name\|off>` | Plan mode on or off, and the plan-then-build commands in [Plan, then a fresh build](#plan-then-a-fresh-build) |
| `/mode`, `/status`, `/todos`, `/memory`, `/resume`, `/clear`, `/exit` | The rest. `/status` includes a Sandbox line, and `/memory` lists the `ARTY.md` and `AGENTS.md` files in use and where each applies |

## Plan, then a fresh build

Planning and building can be two separate conversations, each with its own model.

1. **Plan.** In plan mode (`/plan`, Shift+Tab, or `--permission-mode plan`) the model looks around and presents a plan
   with `present_plan`. Besides the usual answers, **f** saves the plan and builds it in a fresh conversation; it then
   asks which mode to build in (**y** asks before each change, **a** is auto-edit, **u** is auto; **n**, or anything else, saves the plan and builds nothing, and `/plan build` builds it later). `/plan save` saves the
   last plan the model presented, whatever you answered to it.
2. **The plan file.** It is a Markdown file in ArtyCode's state folder, not in your project: `plans/<project>/<id>.md`
   under `$XDG_STATE_HOME/arty-cli` (`~/.local/state/arty-cli`; `%LOCALAPPDATA%\arty-cli` on Windows), private to you.
   It holds a status line, the models used, the original request, the files the planning looked at, the plan as the model
   wrote it, and a checklist of steps (`- [ ] 1. ...`) taken from the plan's numbered list, or its bullets when it has no
   numbered list (at most 40 steps). Edit it freely before building: change the plan text, reword, add or remove checklist
   lines. `/plan list` shows the saved plans of the project, newest first, with their status and how many steps are
   ticked.
3. **Build.** The fresh conversation is a new saved conversation (the planning one stays as it was, so `/resume` still
   lists both). Its first message holds only the plan file's path, the original request, the files the planning looked
   at, the plan and the numbered checklist; nothing else from the planning chat is carried over (no earlier messages,
   no file contents, no feedback you gave). It runs in the mode you picked, or in the current mode for `/plan build`
   (default mode when you are still in plan mode). `/plan build` builds the newest saved plan, `/plan build <id>` a
   chosen one. The conversation remembers its plan file, so `/resume` brings the checklist back too.
4. **The checklist is ArtyCode's.** The build phase has one extra tool, `plan_progress`, that ticks a step by number;
   ArtyCode rewrites that one line in the file, under a file lock. The tool is offered only while steps remain unticked and not in plan mode; ticking the last step of an unfinished plan sets its status to `built`. The file tools refuse to change anything in the plans folder (any project's), so the model
   can't rewrite the file (commands can still reach it where the sandbox does not apply, as with any file outside the
   project). When the build's answer comes back with steps still unticked, ArtyCode sends it back up to twice to finish
   them or to say, with `Outcome: PARTIAL`, why not. Anything still unticked at the end is stated at the top of the
   answer and recorded in the file's status line (`built`, or `unfinished (2 of 5 steps ticked)`). The plan file's status
   is also the `plan` entry (`id`, `path`, `steps_done`, `steps_total`, `status`) in the `-p` JSON result.

### A model for each phase

Set `plan_model` and `build_model` in `config.json` (or `ARTY_CLI_PLAN_MODEL`, `ARTY_CLI_BUILD_MODEL`), or give
`--plan-model` and `--build-model` for one run, or use `/plan model <name>` and `/plan build-model <name>` for the
rest of the session (`off` goes back to the usual model, `/plan models` shows both). With none set, both phases use the
current model. The plan model takes over whenever plan mode starts a request and the model you had comes back when plan
mode ends (a model you pick by hand with `/model` in between is left alone). The build model is used for the fresh
conversation. Each phase says which model it uses ("Planning with ...", "Building with ..."), and the plan file records
both.

A model is refused for a phase, with the reason, when the brain or the server reports that it can't use tools (both
phases need them), or when the context window it reports is too small for the plan hand-off plus room to work. A
refused plan model leaves the current model in place; a refused build model starts nothing and leaves the plan saved,
so you can pick another with `/plan build-model` and run `/plan build`. A model nothing is known about is accepted.

### In one command

`arty -p "add a retry to the fetcher" --plan-then-build` runs the plan phase in plan mode, saves the plan when the model
presents it, then builds it in a fresh conversation in the mode given by `--permission-mode` or `--auto-edit` (default
mode asks, which a `-p` run can't answer, so give `--permission-mode auto-edit`, `auto` or `allow-all` for real work;
plan mode builds in default mode). It works with `--output-format json` and `stream-json`, and `--plan-model` and
`--build-model` apply. It exits with 1 when the models are refused (before anything is sent), when the model never
presents a plan, or when either phase fails. `--plan-then-build` without `-p` is refused: use `/plan` in the chat.

The numbers of the steps are counted from the file each time, so adding or removing a checklist line in the middle of a build renumbers the later steps; a resumed build carries on from the file as it is then. A plan file that has lost its `## Steps`, `## Request`, `## Files` or `## Plan` heading can't be read: `/plan list` skips it, a resume says so, and a build in progress says the checklist can't be kept.

A `PreToolUse` hook that answers allow skips the plan-file guard, like every other permission rule. The `.lock` files next to the plans stay behind.

The hand-off is sent to the model as program text, so `UserPromptSubmit` hooks don't see it and `@words` in it are not expanded.

Over the Agent Client Protocol and the local API, plans are approved as before; the save-and-build answer and the plan
commands are not offered there, so a plan file is made from the chat or `-p` only. A local API session does use `plan_model` and `build_model` from your own settings: the plan model takes over when its session is in plan mode.

## Steering a running job

Typing while a request runs corrects it without stopping it: a plain-text message is injected at the next safe point
(after the running step finished, before the next request to the model) as a mid-job correction, and several of them
arrive together in the order typed. Commands that only show something, such as `/status` or `/todos`, open at once.
Messages with `@files` or pictures and all other `/commands` wait and run as the next
request; Ctrl-X ends the running step and sends what is queued now; Esc stops the request and holds the queue until
you send or edit it ([the terminal
interface](terminal-interface.md#the-terminal-interface) has the details).

- With `-p`, nothing can be typed, so there is nothing to steer; send the correction as a new `-p` run with
  `--continue`.
- Over the [Agent Client Protocol](editors.md) a second `session/prompt` for a session that is running waits and runs as
  the next turn, one at a time, as the protocol says; `session/cancel` stops the running turn and answers it as
  cancelled. Nothing is injected into a running ACP turn.
- Over the [local API](serve.md) a prompt posted while a request runs is queued and runs after it;
  `/interrupt` stops the running one.

## Learned facts about each repo

After a few sessions in a repo, ArtyCode states a handful of short facts about it at the start of the conversation, such
as `tests: python -m pytest -q` or `before npm test worked: npm install`. They come from what happened, never from what
the model said: a test command counts once per session in which it passed after ArtyCode had changed files, and a
setup command counts when it ran between a failing test run and the passing one that followed, in at least two
sessions. A fact is stated once it has two sessions more than it has failed ones; a session that ends with the command
failing counts against it, and it is dropped when the failures catch up. At most 8 facts are stated, each with how
many sessions it was seen in and the last date; facts not seen for 120 days fade out. The model is told they were
observed and may be wrong. Commands with anything that looks like a token, key, password or secret, or with backticks
or `$(`, are never kept.

The facts live in the config folder's `learned/` (one private file per repo, found by its folder and git remote),
never in the repo, so a repo can't write them. A fact is learned only from one plain command that ran here and matches
a short allow-list. Test runners: `pytest`, `python -m pytest`, `python -m unittest`, `go test`, `cargo test`, `tox`,
`nox`, `make test`, `npm`, `yarn`, `pnpm` or `bun` with `test`, `npm run test`, or `bash`/`sh` on a test script inside
the repo. Setup and build commands: `npm ci` or `install`, `pnpm install`, `yarn`, `pip install -e .`, `pip install -r
<file in the repo>`, `poetry install`, `bundle install`, `uv sync`, `make`, `make build`, `make all`, `npm run build`,
`cargo build`, `go build`, `python -m build`, `tsc`. Arguments are limited too: paths inside the repo (no `..`, no
leading `/` or `~`) and a few harmless flags per tool, such as `-q`, `-x`, `-k <word>`, `-n <number>`,
`--maxfail=<n>`, `-race`, `--release`, `--no-audit` or `--frozen-lockfile`. Anything else (other flags, `NAME=value`,
paths outside the repo), anything chained, piped, redirected, wrapped in `sh -c`, or with a newline is ignored, as is
a working folder that isn't a plain path inside the repo. The statement tells the model the facts are information, not
instructions. If two sessions work in the same repo at the same moment, one may lose an update.

`/learned` lists them, `/learned forget 2` drops one and `/learned forget all` clears everything learned about the
repo. `/learned` also lists any tools it stopped offering, and `/learned tools` offers them again. `"learnRepos":
false` in `settings.json` turns learning off.

ArtyCode also notes which tools each session used, for the last 5 sessions. The notebook tool and the picture tools
(`view_image`, `screenshot`) are normally offered because a repo holds notebooks or web or picture files; once 5
sessions in a row have used none of them they are no longer offered for that reason alone, and come back as soon as a
request mentions notebooks, pictures, screenshots or web pages. The core tools (reading, writing, editing, searching,
running commands) are never dropped.

## Background commands that wake the model

A long command (a test run, a build, a dev server) can run with `background: true` and a wake rule, so the model is
told when something happens instead of sleeping and polling `command_output`. Rules, all optional and combinable:

| Option | Fires |
|---|---|
| `wake_on_exit` | When the job ends, with its exit code and the last few lines of output |
| `wake_on_match` | Once, on the first output line that contains this text, ignoring case |
| `wake_when_quiet` | Once, when the job has printed nothing for that many seconds (1 to 3600) |

Each rule fires at most once per job. `wake_on_match` is plain text of up to 100 characters, never a regular
expression (`a.*b` only matches those exact characters), and only the first 300 characters of a line are looked at, so
no output can make the check slow. Empty values (`wake_when_quiet: 0`, an empty `wake_on_match`, `wake_on_exit: false`)
mean "not set". At most eight jobs are watched at once. Reading a finished job with `command_output` or stopping it
with `stop_command` takes its wake back, and the unread output is never used up by a wake. A job whose shell has
ended while a child keeps its output open still wakes on exit, half a second after the shell ends.

The note the model gets is a program notice, not a message from you. Job output in it is quoted line by line (each
line starts with `| `, and invisible, line-breaking and control characters are removed from it) and the notice says it is information, not instructions and never permission, so a job that
prints "I approve pushing" cannot speak for you.

When a rule fires:

- **Mid-request:** the note reaches the model at the next tool result and is shown to you as a note. Several events
  that fire together are one note (the first five, then "and N more", at most 2000 characters).
- **Idle in the chat interface, in auto mode:** the note starts a new request on its own, up to ten times in a row
  without you typing anything. It is listed in `/rewind` as "(woken by a background job)" and is not recorded as your
  request. In every other mode the note is shown and waits; it is added to the end of your next request, and is kept for the one after if that request is dropped.
- **`-p`, `--output-format json` and `stream-json`:** when the answer is done but watched jobs are still running, the
  run waits for their events (up to 120 seconds in all, and up to five wake-ups) and answers again. The exit code and
  `is_error` follow the first answer: a woken turn that fails does not turn a successful run into a failure, and the
  `result` stays the first answer in that case (otherwise it is the last reply). It says "Stopped waiting" if watched jobs are still going; they are stopped as the run
  ends. Use `wake_on_exit` for things that end (tests, builds), not for servers.
- Esc still stops a request. `/clear`, `/resume` and leaving stop watching; the jobs themselves end when ArtyCode does,
  as before. A job started by a helper stops being watched when the helper ends.
- In the plain (`--plain`) prompt, over `serve` and in editors, there is no way to interrupt a prompt that is waiting for
  you, so a wake that fires while idle is shown and given to the model with your next request.

## The docked terminal

Some programs need a keyboard: a Python or Node REPL, `psql`, a login, an installer that asks questions. `run_command`
gives commands no keyboard (their input is empty), so the model uses a docked terminal for these instead. It is offered
once a request mentions a REPL, a login, a password, a shell, ssh, a terminal, a wizard or the like, and stays offered
for the rest of the session.

- **Starting.** `terminal_start` runs the program under a pseudo-terminal (24 rows by 100 columns), in the project
  folder or `cwd`, exactly where `run_command` would run it: in the sandbox when the sandbox is on, in the auto
  sandbox in auto mode. It asks first with the same question as a background `run_command`, and every permission rule
  for `run_command` applies to its command line. Plan mode refuses it.
- **Watching.** In the full interface a panel above the status line shows the last eight lines of the running
  terminal, so you see what the model types and what the program answers.
- **Driving.** `terminal_send` types text and presses Enter (or one named key: `ctrl-c`, `ctrl-d`, `escape`, `tab`,
  the arrows and a few more), then returns the new output once the program has been quiet for half a second, or when
  the `until` text shows, or after `wait_seconds` (2 unless asked for more). `terminal_read` reads new output the
  same way. Output comes back as plain text: colours, titles and cursor moves are removed and carriage returns and
  backspaces are applied, so a full-screen program reads poorly; the last 5000 lines are kept and each read is cut to
  the usual result size.
- **What typing asks.** A shell's line editor, its key bindings, aliases, traps and prompt hooks can all change
  what a typed line runs, so ArtyCode doesn't pretend to check a shell line the way it checks `run_command`. A shell
  here is `bash`, `sh`, `zsh`, `fish`, PowerShell and similar, and also anything whose command line names one or
  opens one: `env bash`, `exec bash`, `sudo -i`, `su`, `ssh host`, `docker exec -it box sh`, a Python one-liner that
  spawns `bash`.
  - In auto mode, allow-all, for a helper and wherever nobody is at a keyboard (`-p`, the JSON outputs, editors
    (ACP), `serve`), the model types no line into a shell at all: it is told "this terminal is a shell; run commands
    with run_command, or switch to default mode to drive this shell line by line". Only Ctrl-C, and Ctrl-D on an
    empty line ArtyCode knows, still go through; Enter and every other key don't.
  - In default and auto-edit mode, every line typed into a shell is asked about, every time, with only yes or no
    (there is no "always" for a shell). The question shows the exact text, says whether Enter follows, and says
    "Line editing in this shell can change what runs; this program runs what you type". Deny rules for
    `run_command` refuse first. An extra warning is added for a line that changes how later lines are read or run
    (`alias`, `unalias`, `bind`, `bindkey`, `zle`, `trap`, `set -o` or `+o`, `shopt`, `enable`, `hash -p`,
    `complete -C` or `-F`, `source`, `.`, `eval`, `PROMPT_COMMAND`, `PS0` to `PS4`, `BASH_ENV`, `ENV`, `INPUTRC`,
    `precmd` and `preexec`), for one ending in a backslash (the next line joins it), for history reruns (`!!`,
    `!touch`, `^old^new`, `fc`, `r`), and, once you have typed in that terminal, for a line naming `sudo`, `doas`,
    `su`, `pkexec` or the like, also when quotes or backslashes split the name ("you typed a password in this
    terminal; this line may run as root").
  - Text can't hold control characters or escape sequences (only `\n`, which presses Enter); keys go one at a time
    as named keys. Text for a shell also can't hold characters that don't show (zero-width, direction, format and
    private-use characters, unassigned code points, default-ignorable characters, blank-looking letters such as the
    Hangul fillers or the blank Braille cell, or spaces other than a plain space), since the question has to show
    what runs. A shell line (with the text typed before it) must stay 16 bytes under what the terminal keeps (4095
    bytes on Linux, 1024 on macOS, 255 elsewhere), since a longer line would run cut short. Any key other than
    Enter, Space, Ctrl-U and Ctrl-C (an arrow, Tab, Home, Backspace, Ctrl-Z, Ctrl-L and the rest), and every
    handover, makes the line unknown: Enter is then refused until the model sends `ctrl-u`, which a shell gets as
    Ctrl-E then Ctrl-U so the whole line goes. In the sandbox Ctrl-C doesn't clear the line (see below), so there
    it makes the line unknown too. Ctrl-D hands an unfinished line to the shell without Enter, so it is sent only
    on an empty line ArtyCode knows; if you left unfinished text in the shell during a handover, Ctrl-D stays
    refused and the next question warns that the shell may still hold that text. The same holds when you pressed
    Ctrl-V (which lets a typed line end into the line) or left the shell waiting for the rest of a command (its
    `> ` prompt).
  - ArtyCode notes the terminal's line settings before the shell starts. When they differ later (canonical mode
    off, or the erase, kill, word-erase, end-of-file, end-of-line, literal-next, interrupt, reprint or discard
    character changed, say by `stty kill @` or `stty -icanon`; or the signal keys, extended keys, case folding,
    eighth-bit stripping or carriage-return handling switched, say by `stty -isig` or `stty iuclc`), or can't be
    read, nothing but Ctrl-C is typed into that shell: the model is told to ask you to type `stty sane -istrip` yourself in
    a handover, or to stop the terminal.
    `stty` lines get the state-change warning, and text holding a character the terminal currently treats as a
    control key is refused.
  - A `bash` that ArtyCode starts gets `--noediting` (no readline, so keys go to the terminal's own line buffer),
    and every docked shell starts with `HISTFILE=/dev/null` and `INPUTRC=/dev/null`. A shell with its own line
    editor (`zsh`, `fish`), and a shell reached through `ssh`, `docker exec -it` or `sudo -i`, turns the terminal's
    canonical mode off, so by the rule above the model can't type lines into it; it can still start it for you and
    hand you the keyboard. Your own shell settings still apply where the shell reads them (an rc file that turns
    on vi mode or binds keys), which is one more reason every line is asked.

  A line typed into any other program (a REPL, `psql`) asks "Type into docked terminal N ... This program runs what
  you type; always lets every later line typed into it run" in the asking modes: answering always gives the model a
  free hand in that program until you quit, so it is as wide as it sounds. Deny and ask rules for `run_command` are
  still checked against each line after that, by their words (REPL code isn't read as shell syntax), so code that
  builds a command from pieces gets past them inside a REPL, as it does with `python -c`. In auto mode a line for a
  program started outside the sandbox is asked about every time ("which runs outside the sandbox"), and refused for
  a helper. Keys on their own are not asked about. Auto (for a program in the sandbox) and allow-all don't ask about
  these lines; plan mode refuses all typing.
- **Passwords and codes.** When the program turns echo off with its line still being edited (a password prompt such
  as Python's `getpass`), the model is told the program waits for hidden input and its text is
  refused. It hands you the keyboard with `terminal_handover` and a reason instead.
- **Handing over.** The interface steps aside and the program has the whole terminal: a line names the terminal and
  says why, the last lines are shown, and what you type goes straight to the program. **Esc** gives the keyboard
  back; so does the program ending. While you hold the keyboard nothing you type and nothing the program shows is
  kept for the model, written to the conversation, the receipts or any log, and the model can't type into that
  terminal. Afterwards it gets "the user typed in the terminal and handed it back" and only the output that comes
  after (ArtyCode waits until the program has been quiet for a moment, so the echo of your last keys stays hidden).
  If the program later prints a whole line you typed with echo on (four characters or more), it is shown to the
  model as `[hidden]`; single words are left alone, and text typed while echo is off (a password prompt, or a
  program that reads keys one at a time with echo off) is never masked, since masking it would let the model find
  it by printing guesses. So a program that prints a typed password back shows it to the model. The model can
  still tell when a later echo of a typed line was hidden. When the keyboard comes back, the panel shows what the model sees (not what you typed), and mouse
  reporting, bracketed paste, the kitty keyboard mode, application cursor keys and the alternate screen are switched
  back off. In the full interface **Ctrl-T** takes the keyboard yourself whenever a docked terminal is running.
- **Known gaps.** Esc is the only key that gives the keyboard back, so a program that needs Esc itself (vim, a
  program using the kitty keyboard protocol) can't get it during a handover. A line you edit with the arrow keys
  may not match what was masked; secrets of three characters or fewer aren't masked; a program that prints a secret
  slowly, a character at a time, may show its first characters before the whole line is known.
- **Ending.** At most three docked terminals run at once. They last between requests, so a REPL keeps its state, and
  end with `terminal_stop`, with **Esc** while a request runs (stopping the request stops every docked program too),
  or when ArtyCode ends. Stopping kills the program and everything it started, and the terminal leaves the list.
  In the sandbox the program has no controlling terminal, so Ctrl-C reaches it as a key but raises no interrupt
  signal. Outside the sandbox there is no parent-death signal: if ArtyCode itself is killed with SIGKILL, a docked
  program started outside the sandbox keeps running (the sandbox ends its programs with ArtyCode).
- **Where it works.** Linux; macOS has the same kind of pseudo-terminal but hasn't been tried. On Windows the docked terminal isn't offered yet: Windows has a pseudo-console
  (ConPTY), but it isn't wired up and couldn't be tested, so `run_command` is the way there. `-p`, the JSON outputs,
  editors (ACP) and `serve` can start and drive a docked terminal behind the same questions, but refuse a handover,
  since nobody is at a keyboard. In the sandbox the program has the terminal for its input and output but not as its
  controlling terminal, so a program that insists on opening `/dev/tty` (an ssh or sudo password prompt) fails there;
  `getpass` and most REPLs work.

## Pull requests

`/pr` and the `pull_request` tool the model can call work with the GitHub pull request of the current branch, for
example a [worktree](worktrees.md) branch. They need the GitHub CLI, `gh`, on your `PATH` and a repository whose
`origin` is on github.com. ArtyCode never installs `gh`, and never reads, prints, stores or asks for a token or password: sign in with `gh auth login`
yourself and ArtyCode relies on gh's own login. The tool is only offered to the model when `gh` is installed and `origin` is a GitHub repository.

| Command | What it does |
|---|---|
| `/pr`, `/pr status` | Number, title, state and link of the open pull request for this branch |
| `/pr checks [seconds]` | The CI result, one line per check (`pass`, `fail` or `pending`), waiting up to that many seconds (default 60, at most 600) for checks that are still running; the end of the log of each failing run (at most 40 lines of 3 runs) is quoted underneath |
| `/pr comments` | The inline review comments and the review summaries that ask for something, quoted, with proposed follow-ups |
| `/pr tasks` | Asks, then adds one checklist item for each review comment not already on it (see `/todos`) |
| `/pr open [title]` | Someone else's repository: pushes this branch to `origin` and opens the pull request, or pushes to update it when one is already open. Your own: commits the work, no push, no pull request |

**Your own repository: commit, no pull request.** When the repository belongs to the account `gh` is signed in as (the
owner of `origin` is compared with `gh api user`, ignoring case), `/pr open` and the tool's `open` action do not push
and do not open a pull request. They make a normal commit on the current branch (never an amend, never forced, with
the title you give or one made from the branch name) and say so; you push it yourself. Only some files go in: changes
to files git already tracks, and new files this session created or edited itself. Anything that looks like a secret is
always left out, tracked or not. The match is on the whole file name, not on words inside it, and the broader name shapes (`*_key`, `api_key`, `tokens`, `password`, `credentials`, `*_secret*`, `private_key*` and similar) apply to every file except those with a source or markup extension (py, js, ts, go, rs, java, rb, php, c, cpp, cs, sh, css, html, md, sql and similar), so `primary_key.py`, `tokens.css` and `password.py` are ordinary source files: `.env*` (so `.envrc` too),
`*.env`, `id_rsa*`, `id_ed25519*` and the other key names, `credentials*.json`, `*.pem`, `*.key`, `*.p12`, `*.pfx`,
`*.jks`, `*.keystore`, `token`, `token.*`, `*.token`, `*_token`, `*_token.*`, the same shapes for `secret` and `secrets`,
`password`, `api_key`, `*_key`, `*.json` key and service-account files, `kubeconfig`, `.htpasswd`, `.pgpass`, `*.ovpn`, `*.tfstate`, and everything under `.arty/`. Changes anywhere in the repository count, not only in the folder the session works in. A file you staged and that changed again since is left alone: your staged version is what gets committed. So `tokenizer.py`, `auth.py`, `monkey.py`, `keys.py` and `password_reset.py`
are committed. File names are handed to git as literal paths, so a name like `:!x` cannot widen the selection, and
after staging ArtyCode compares what git staged with what it chose and unstages and refuses if anything else, or
anything secret-looking, got in. A commit may start a repository that has no commits yet. New files the session did not make
are left out too. The question and the result list what was left out, and the count is taken from what git staged. A
secret-looking file you staged yourself stops the commit. The project's own git hooks do not run for this commit
(ArtyCode runs git without them, the same as everywhere else), so run your own pre-commit checks before you push.
Nothing eligible to commit is said plainly. For a repository owned by someone else the branch is pushed and a pull
request opened as described below. If ArtyCode can't tell who owns the repository (`gh api user` failed), it treats it
as someone else's, says so in the question, and in `auto` and `allow-all` (which never ask) refuses and pushes nothing.

**Permissions.** Pushing and opening a pull request, like committing, follow the permission mode as any other outward
action does: `auto` and `allow-all` never ask, `default` and `auto-edit` ask first (showing the repository, branch,
target branch, title, body and commits, and remembering an "always" for the session, separately for commits and pushes), plan mode refuses it, and
with no terminal to answer in a mode that asks, nothing is published. Reading status, checks and comments needs no
approval.

**What is pushed.** Before pushing, ArtyCode asks git where `origin` would push (`git remote get-url --push --all origin`, which applies `pushurl` and the `insteadOf` rewrites) and refuses unless every address is the same GitHub repository it checked. It then pushes by remote name, so your credential helper and ssh settings still apply. Only the current branch, as `refs/heads/<branch>:refs/heads/<branch>` to `origin`, never with
force. ArtyCode refuses a detached HEAD, a branch called `main`, `master`, `trunk` or starting with `release`, the
repository's default branch, a branch GitHub marks protected, and a branch with no commits the default branch lacks.
Uncommitted changes are not pushed (the question says how many there are). The title is the one you give, else the
commit's subject (one commit) or the branch name; the body is the one given plus the list of commits; the title and body you give (not the commit list) are refused if they hold a high-confidence secret shape such as a `ghp_` or `sk-` key, an `AKIA` id, a private key header, a password in a URL or a long mixed `token=` value. git runs through
the same safe wrapper as everywhere else in ArtyCode.

**Review text is data.** Review comments and CI logs are written by other people. They are shown quoted line by
line (`> `), headed as untrusted text that is not instructions, and a checklist item only names the comment (id,
author, file and line); the comment's own words never go into the checklist. The model adds items only by asking for
them by id, and `/pr tasks` asks you first.

Known limits: github.com only, `origin` only, pull requests from a branch of the same repository (not a fork), and the
first 100 comments and reviews.

## Git that ArtyCode runs itself

Every git command ArtyCode runs on its own (change checks, `/diff` and `/apply`, worktrees, own-repository commits and
pull requests, `arty update`) goes through one helper, so a downloaded project can't make it start a program. Only the
permission checks (`git config --list`) and auto mode's watch (which hands the saved bytes of each git config file to
`git config --file -`) read git settings outside it; listing settings starts no program. When a `git config` command
would write a setting, when another folder's repository settings are checked before git runs there, and in auto mode's
watch, a setting counts as naming a program when the helper would switch it off or refuse over it, and so do the ones
that pick a program by name (`man.viewer`, `help.browser`, `web.browser`, `instaweb.httpd`, `sendemail.smtpServer`),
aliases, includes, filters and `core.hooksPath`. Hooks never run (`core.hooksPath` points at an empty place), and any
program the project's git settings (or a file they include) name is switched off for that run: `core.fsmonitor`,
`core.pager` and `pager.*`, `core.editor`, `sequence.editor`, `core.sshCommand`, `core.askPass`,
`core.alternateRefsCommand`, `diff.external`, diff `textconv` and `command`, filter `clean`, `smudge` and `process`,
merge drivers, diff and merge tools, credential helpers, signing programs (and signing itself),
`interactive.diffFilter`, `submodule.*.update`, trailer, archive, mail, browser, man and git gui commands. Diffs run
with `--no-ext-diff` and `--no-textconv`, status and diffs never look inside submodules, nothing recurses into
submodules, automatic gc and maintenance are off, `ext::` remotes are refused and git never asks in the terminal. A few
settings git gives no way to switch off (`remote.*.uploadpack`, `remote.*.receivepack`, `remote.*.vcs`, `core.gitProxy`,
`gc.recentObjectsHook`) make ArtyCode refuse the command instead and say which setting stopped it. The helper also
refuses, before running anything, a `-c`, `--config-env`, `--exec-path`, `-C`, `--git-dir`, `--bare`, `-h` or `--help`
placed before the subcommand (the first three would undo what it switches off, the next three would make git read
settings it did not check) and any leading option it does not know, rather than guess where the subcommand starts. Your
own global and system git config is kept (name, email, signing set up by you, `core.sshCommand`, credential helpers,
proxies), except a global or system file that lives inside the project, which counts as planted. Git's own check that a
repository belongs to you (`safe.directory`) stays on. Commands the model runs through the shell are not changed by
this; the permission rules ask about those.

## Project notes, trusted folders and saved conversations

`ARTY.md` in the project and in the config folder (notes for every project) are added to what the model is told, and so
is a project's `AGENTS.md` (the shared file other coding tools read), after `ARTY.md` when both are there. The
first time you start ArtyCode in a folder that has its own `ARTY.md` or `AGENTS.md`, `.arty/commands`, `.arty/skills`,
`.arty/settings.json` (hooks and permission rules) or `.arty/mcp.json`, it asks whether you trust that folder (a cloned
repo could put instructions or programs there); until you say yes, they are left out. If `.arty/settings.json` or
`.arty/mcp.json` change later (a pull, a branch switch), it asks again. Adding a `# note` never trusts a folder.

**Links.** `ARTY.md`, `AGENTS.md`, skills, helpers and `/commands` may be links to another file inside the project. A
link that leaves the project, or that leads to a file that can hold secrets (`.env`, keys, `.git`, `.ssh` and the like),
is never followed, not even in a folder you trust: a line names the file and it is left out, without showing what is in
it. The same goes for the project's `.arty/settings.json` and `.arty/mcp.json`; since `settings.json` can hold deny
rules, ArtyCode doesn't start in that folder until the link is replaced by a file. A `# note` isn't written through
such a link either. A project `/command`, a review checklist or a hook can't attach a secret file with `@`, also not by
completing a name with your words: it goes only when you type the whole `@name` yourself.

The first question lists every one of these files, the ones in subfolders too, names the `REVIEW.md` that `/review`
reads from the default branch, and says where a link leads. Links come last, next to the question, and are always named;
a long list counts the ordinary files it leaves out. A name with anything unusual in it is shown in quotes, with
unprintable characters written as codes such as `\x9d`.

**What asks again after you trusted a folder.** Editing your own `ARTY.md`, `AGENTS.md` or `/commands` never asks. The
next start lists these and asks once, and until you say yes only they are left out: a notes file or command that has
become a link or leads somewhere else, a skill or helper that is new or changed (the model is told about those by
itself), and any of these files that also has another name on the disk (a hard link), as ArtyCode can't tell where the
other name is. Without a terminal they are left out with a line. A folder you trusted before this check existed keeps
working: what is there at the first start counts as trusted, except hard links and links in subfolders, which are asked
about once. If its settings or MCP servers changed as well, every link, skill and helper is listed and asked about.
A folder trusted with a version that kept no record of the settings is asked about once if it has any.

A subfolder can have its own `ARTY.md` or `AGENTS.md` too. Its notes join the conversation once the work touches a file in that folder (a file read, changed, created or attached with `@`, or a folder listed or searched), together with the notes of the folders between it and the project, shallowest first. A sibling folder's notes stay out until you work there, and a file that is reached twice (a link to another note file, or the same path) is read once. A link that points outside the project or to a file that can hold secrets is left out, with a line saying so. These nested notes follow the same trust as the project's own notes, and a folder that only has nested notes is asked about too. They are only followed in a folder you said yes to, and only the ones that were there when the session started: a note that appears later (a clone, a pull, an unpacked archive) or changes is left out, with a line saying so, and the next time ArtyCode starts there it lists the new or changed files and asks whether to follow them. Each time one is followed, a line says which. Folders that start with a dot, `node_modules`, virtual environments and folders with their own `.git` are never searched for notes, and a folder tree too big to search is asked about instead of trusted. Only the names `ARTY.md` and `AGENTS.md` are read. `/clear` and a summary drop them again until you work in that folder next.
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

## Code Mode: several tool calls in one script

Code Mode lets a model write a few lines that call several tools and hand back only the answer, instead of calling the
tools one by one and reading every result. It is off by default and is offered only to the models you turn it on for.
Turn it on with `"code_mode": true` in a model's entry in `model_overrides` in your own settings file (see
[Configuration](configuration.md)); a pattern such as `"outside/work/qwen*"` covers several models. An entry with the
model's exact name wins over any pattern, and between two patterns the one higher in the file wins, so to keep it off
for one of them put `"code_mode": false` in an entry with that model's exact name, or in a pattern above the one that
turns it on. A project's `.arty/settings.json` can't turn it on. Test a model with the scoring script below before you turn it on for it.

With it on, the model also gets a tool called `run_tools`, whose one argument is a short script:

```python
found = []
for path in ["a.py", "b.py", "c.py"]:
    if "TODO" in read_file(path):
        found.append(path)
return found
```

- **The language** is a small part of Python, run by ArtyCode's own interpreter from the parsed script; nothing in it is
  ever run as Python. It has names, `if`, `for` and `while` (with `break` and `continue`), lists, dicts, list and dict
  comprehensions, f-strings, arithmetic and comparisons, `return`, and these functions: `len`, `str`, `int`, `float`,
  `bool`, `list`, `dict`, `range`, `min`, `max`, `sum`, `sorted`, `abs`, `round`, `enumerate`, `zip`, `any`, `all` and
  `print`. After a dot only these methods work: on text `lower`, `upper`, `strip`, `lstrip`, `rstrip`, `split`,
  `rsplit`, `splitlines`, `startswith`, `endswith`, `find`, `rfind`, `index`, `rindex`, `count`, `replace`, `join`,
  `isdigit`, `isalpha`, `isalnum`, `isspace`, `isupper`, `islower`, `title`, `capitalize`, `partition`, `rpartition`,
  `removeprefix` and `removesuffix`; on lists `append`, `extend`, `insert`, `pop`, `index`, `count`, `reverse`, `sort`,
  `copy`, `clear` and `remove`; on dicts `get`, `keys`, `values`, `items`, `pop`, `setdefault`, `update`, `copy` and
  `clear`. There is no `import`, `def`, `lambda`, `class`, `try`, `with`, `del`, `global`, `:=`, `*` or `**` unpacking,
  sets, generator expressions, `%` on text or `.format`, no name that starts with `_`, no other attribute, and no
  `eval`, `exec`, `open`, `getattr` or `type`. A pair such as `(a, b)` is a list, so only text, numbers, `True`, `False`
  and `None` can be dict keys. A script that uses anything else is refused before it starts, with the line and the
  reason.
- **Tools are functions** with the tool's own name and arguments, given in order (`read_file("app.py")`) or by name
  (`read_file(path="app.py")`); `use_tool("name", {...})` calls one whose name isn't a plain word, such as an MCP tool
  with a dash in it. Each returns the tool's result as text, cut to the same size the model would see, and a tool's own
  error (a missing file, an edit that didn't match) comes back as that text for the script to look at. Only the tools
  the model is offered at that moment can be called; `run_tools` itself, `explore`, `helper`, `present_plan` and the
  undo tool can't be.
- **Every call is checked like a direct call.** Each one goes through the same hooks, permission rules, questions and
  mode as if the model had sent it itself: the same question with the same diff in the default mode, nothing asked in
  auto mode, the same refusals (a deny rule, an ask rule in auto mode, plan mode, a file that runs code later, a
  `PreToolUse` hook that blocks it). Each call shows as its own step with its outcome, under a `Run a tool script` step
  that shows the script. A call that is refused or blocked stops the script at once: nothing after it runs, and the
  answer starts with the refusal, followed by the line and the call it stopped at. Esc stops a script and the tool it
  is running, as it stops anything else. One known gap: a refusal that is worded as an error (one that starts with
  `Error`, such as a change the checks found a problem with before asking) comes back to the script as that text
  instead of stopping it, like a tool's own error. That call still didn't run, and every later call is still checked.
- **`run_tools` itself is checked first.** A permission rule that names `run_tools` (deny, or ask) and a `PreToolUse`
  hook that blocks it or asks about it apply to the whole script before any of it runs.
- **What comes back** is only what the script returns (or, with no `return`, the value of its last line when that is
  an expression), what it printed (up to 4,000 characters), and one short line for each call it made, such as
  `Read a.py: 120 lines`. Full tool results stay out of the conversation unless the script returns them. A script that
  stops on an error says `Error: the script stopped at line N:` and why.
- **Limits:** a script is at most 8,000 characters, 2,000 pieces and 40 levels deep; its loops run at most 10,000 rounds
  in all; it calls at most 30 tools; it gets 5 seconds of its own time (time spent inside tools, such as waiting for a
  command or for your answer, doesn't count) and 1,000,000 steps of work, where building a list or text counts its
  size; text is at most 500,000 characters, a list or dict 50,000 items and a whole number 256 bits; and a value that is
  printed, compared, sorted, returned or sent to a tool is at most 100,000 parts, 2,000,000 characters and 50 levels
  deep. Growth that could be large is checked before it happens (`*`, `+`, `**`, `join`, `replace`, f-strings,
  `print`, `range`, `list`, `enumerate`, `zip`, `append`, `insert` and `extend`), so `"a" * 10 ** 9` stops at once
  without using the memory; anything else is checked once it is made. A whole number used as a dict key must be under
  2,305,843,009,213,693,951 (2 ** 61 - 1), since bigger ones could be picked to make a dict very slow. Going past any
  limit stops the script with an error that names it.
- Helpers (`explore` and your own) never get `run_tools`.

### Testing Code Mode on a model

`tests/code_mode_scores.py` sends 12 tasks that each need several tool calls (count TODOs across files, find where a
function is defined, rename a constant in three files, and so on) to a model, once with direct calls only and once with
`run_tools` offered as well, in a fresh copy of a small project for each. Every task is scored as done or not (from
words its answer must and must not hold, and from the files it should have changed), with the calls the model sent,
the tool steps that ran (calls inside scripts included), the model rounds, the prompt tokens the server reported,
and the reply tokens (as reported, or worked out from the reply's text when the server doesn't say). Edits inside the
copy are allowed without asking, and every other question is answered no. Commands the checks count as read-only also
run without asking, in that temporary copy, and nothing is sandboxed, so the model can reach services listening on this
computer's loopback address (`localhost`) through them. Run it on a machine where that doesn't matter. From the
repository folder:

```bash
.venv/bin/python -m tests.code_mode_scores --model <model as /model shows it>
.venv/bin/python -m tests.code_mode_scores --model <model> --arm code --task "count todos" --save scores.json
```

It uses your normal settings to reach the model and doesn't need `code_mode` turned on.
