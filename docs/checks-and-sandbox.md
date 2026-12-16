# Checks after edits, project map and sandbox

[Back to the README](../README.md)

After every `write_file`, `edit_file` or `multi_edit`, ArtyCode checks the file and tells the model what broke: Python
syntax and JSON in-process, `ruff` or `flake8` when the project configures one (`ruff.toml`, `[tool.ruff]` in
`pyproject.toml`, `.flake8`, or a `[flake8]` section in `setup.cfg` or `tox.ini`), `node --check` for JavaScript, and
`bash -n` plus `shellcheck` for shell scripts. Only programs found outside the project folder are run, never ones the
project ships, and each gets 15 seconds. flake8 is skipped when its config has a `[flake8:local-plugins]` section,
because that loads Python code from the project. Turn it off with `"lintAfterEdits": false` in `settings.json`.

On top of that, ArtyCode asks a fast checker for the new errors in the file it just changed, when one is installed on
your machine, and puts a short list (ten lines at most) in the tool result so the model fixes them in the same turn:

- Python: `pyflakes`, or `ruff` limited to its pyflakes rules, unless the project configures `ruff` or `flake8`
  (those run as above).
- TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`): `tsc --noEmit` with the project's `tsconfig.json`, and only if that file
  exists; only the lines that start with the changed file's name are kept. tsc runs only inside the sandbox (Linux
  with bubblewrap, as for auto mode) and is skipped everywhere else, because a project's `tsconfig.json` can tell tsc
  to write files anywhere it may write (`tsBuildInfoFile`, `generateTrace`), whatever is given on the command line.
- Go: `gofmt -e` for syntax. `go vet` on the file's package, when the project has a `go.mod`, only if you set
  `"goVetAfterEdits": true` in your own `settings.json` (a project's settings can't turn it on): on a cold build
  cache it rarely finishes in 5 seconds. Both run offline and with the Go you installed: `GOTOOLCHAIN=local`,
  `GOPROXY=off`, `GOFLAGS=-mod=readonly` (in place of your own `GOFLAGS`), `GOWORK=off` and `CGO_ENABLED=0`, so they
  never download modules or toolchains and never run a `go1.X` program found on your `PATH`. A module that is not in
  your module cache gives a "module lookup disabled" line, which is left out.

These checkers follow the same rules as the linter: only programs found outside the project, run in the sandbox when
there is one, and never in a way that asks anything. Each gets 5 seconds and is stopped after that, or when you
interrupt, together with any programs it started (on Windows only the checker itself is stopped), so an edit never
waits long. Turn them off with `"diagnosticsAfterEdits": false` in `settings.json` (the linter above stays on).

At the start (and after `/clear` or a summary) the model gets a short map of the project: the files with their main
classes and functions, the most used first, tests last, about 3,600 characters at most. It is built with the standard
library and cached in the config folder's `repomap/`, so only changed files are read again. Turn it off with
`"repoMap": false`.

`--sandbox`, or `"sandbox": true` in `settings.json`, runs every command in a sandbox as well as asking first as
usual. On Linux it also works in a copy of the project, and changes reach your folder only when you bring them in
with `/apply` ([Working in a copy](#working-in-a-copy-review-then-apply) below):

- Linux: bubblewrap (`bwrap`, install it with your package manager). The system is read-only, the project folder is
  writable except the parts that make programs run later (`.git/config`, `.git/hooks`, `.git/info`, the same parts of
  every submodule's git folder under `.git/modules`, and the `.arty` folder stay read-only, and `.git` itself and the
  folders on the way to those parts can't be renamed or swapped for a copy, so change git settings or hooks outside the
  sandbox), `/tmp` is private, and secrets in your home folder (`~/.ssh`, `~/.gnupg`, cloud and `gh` logins,
  `.netrc`, `.git-credentials`, ArtyCode's own config folder with your API key, shell histories, cargo, gradle, maven
  and git credential files, browser profiles, keystores and key files at the top of your home folder, and others)
  look empty. Your
  runtime folder (`/run/user/<uid>`, with the session bus and keyring and agent sockets) is empty too, the SSH agent
  socket is hidden wherever it lives, and environment variables that look secret (names with KEY, TOKEN, SECRET,
  PASSWORD, AUTH and the like) or point at the session bus or an agent are left out. The rest of your home folder
  stays readable so toolchains keep working.
  A project with no `.git` or `.arty` yet has nothing to protect: a sandboxed command can run `git init` or make
  `.arty` and write hooks or settings into them, and git run outside the sandbox (your shell prompt, a hook) would
  then run what was planted. Keeping a name that doesn't exist yet read-only would need bubblewrap to make a
  placeholder for it in your real project folder, which ArtyCode doesn't do. In a folder where a sandboxed command
  made a new repository, look at `.git/config` and `.git/hooks` before you run git there yourself.
  Even in a project that has them, a sandboxed command can still plant git settings that run a program the next
  time you use git there, for example a nested repository or a `.git` file in a subfolder that points at a folder
  it controls. Working in a copy (the default, below) keeps git's own files, links and the usual hook files from
  being brought back, but `/apply` still brings in every ordinary file the diff shows, so read it. With
  `"sandboxReview": false` the sandbox works directly in your folder, doesn't look for those, and the welcome screen
  and `/status` say so; for repositories that matter then use auto mode, which watches the files that can run code
  later after every command and puts changes back.
- Windows: an AppContainer and a Job Object. The command can change only the project folder (it starts in a
  `Project:` drive there), can't read your user folder, and everything it started ends with it. A project folder that
  holds your whole user folder is refused. A program only runs inside it when app containers may read its folder
  (`ALL APPLICATION PACKAGES` in the folder's permissions). `Program Files` allows that, so Python installed for all
  users works; programs installed only for you (under `AppData`), a virtual environment outside the project, or a
  folder with permissions of its own can't be run inside it (`icacls <folder>` shows them).
- No network unless you also set `"sandboxNetwork": true` in your own `settings.json`.

It is off by default. When it can't run (no `bwrap`, or a container that blocks it) ArtyCode says so and runs commands
without it; `"sandbox": "required"` refuses commands instead. A trusted project's `.arty/settings.json` can switch
the sandbox on or make it required, never off, and can't turn the network on. Helpers' commands and the ones you type
after `!` run in the sandbox too; hooks, MCP servers, the headless browser for `screenshot` and the checks after
edits don't.

The welcome screen and `/status` show a Sandbox line: `off`, `on`, `required`, `on, but fell back` (switched on, but it
can't run here, so commands run without it) or `required, but can't run here` (commands are refused), with the reason
when there is one.

## Working in a copy (review, then apply)

With the sandbox on Linux, ArtyCode doesn't let commands or edits touch your project folder. It works in a copy, and
you bring the changes back once you have looked at them. `/apply` brings in whatever the diff shows: a changed
`Makefile`, `.vscode` settings or `package.json` scripts are ordinary changes that can run programs later, so read
them before you say yes.

- In a git repository with at least one commit the copy is a git worktree beside the project, in
  `<project>.worktrees/review-<key>`, on its own branch `arty/review-<key>`, made from the last commit (uncommitted
  changes in your folder are not in it). Anywhere else it is a plain copy of the folder in ArtyCode's state folder
  (`~/.local/state/arty-cli/review/`). The start note says where it is. Inside the sandbox only the copy is writable;
  your folder and its git folder are read-only, so git can read the history in the copy (`git status`, `git diff`,
  `git log`) but can't commit there, and nothing written in the copy can change git's settings or hooks for your
  folder. ArtyCode's own file tools refuse any path in your folder or its git folder, in every mode (allow-all too),
  and name the matching path in the copy instead.
- `/diff` stops the session's background commands and shows what the copy changed against your folder: a unified diff
  for text, one line for binary files and files that only became runnable, and renames as one line. `/apply` stops
  them too and reads the copy again: when that is exactly what `/diff` showed it lists the changes, otherwise it shows
  the whole diff it is about to apply first. After your yes it reads the copy once more and applies nothing if
  anything changed since it was shown, then writes the changes into your folder as uncommitted changes (a patch: you
  look at them with your own `git diff` and commit them yourself).
  `/discard` throws every change away and starts the copy again from your folder. With `-p`,
  `--review-result diff` prints the diff when the answer is done and `--review-result apply` brings in whatever the
  copy holds at the end of that run, when the answer finished, and prints the summary of what it applied (exit code 1
  when it was refused); with `--output-format json` or `stream-json` the result
  object gets `review_result` and `review` fields instead.
- ArtyCode brings changes back itself, outside the sandbox, by comparing file contents with a record of where the copy
  started (kept in the state folder, where commands can't write). It never runs git in the copy to do it, so the
  copy's git settings, hooks and attributes play no part. The only git it runs is on your folder (to make and remove
  the worktree, to read your git settings, and to ask which new files your `.gitignore` leaves out), with hooks and
  fsmonitor switched off and every `GIT_` variable taken out of its environment.
- Links are never applied: a new or changed link in the copy is only listed, and you make it yourself if you want it
  (removing a link your folder already has is applied). Nothing is written through a link or a file on the way in
  your folder, and nothing is read or written by following a link: a folder swapped for a link while `/apply` runs
  stops it.
- Never applied, only listed: anything under a `.git` file or folder at any depth (a nested repository or a `.git`
  file pointing elsewhere), `.arty`, `.gitattributes`, `.gitmodules`, `.gitconfig`, `.lfsconfig`, hook managers'
  files (`.githooks`, `.husky`, `.pre-commit-config.yaml`, `lefthook.yml` and its kin, `.overcommit.yml`,
  `.lintstagedrc*`, `lint-staged.config.*`, `simple-git-hooks` files, `commitlint.config.*`, `.commitlintrc*`,
  `.huskyrc*`, `husky.config.*`, `lefthook` files in any format, `.pre-commit-config.yml`), a `package.json` at any
  depth whose hook keys changed (`simple-git-hooks`, `lint-staged`, `husky`, `commitlint`, `gitHooks`, `ghooks`,
  `pre-git`, git hook names such as `pre-commit` or `prepush` at the top, in `scripts` or under `config`), the hooks folder and included config files that any of your git settings name
  (`core.hooksPath`, `include.path`, `includeIf`, from the system, your own, the repository's and the worktree's
  settings) and anything that would replace a folder on their way, and the git parts (`HEAD`, `config`, `commondir`,
  `gitdir`, `packed-refs`, `objects`, `refs`, `hooks`, `info`, `worktrees` and the like, with everything under them)
  of any folder that holds an entry named `HEAD`, in the copy or in your folder. Names are matched the way the
  most forgiving file systems compare them: in any case, ignoring invisible format characters and trailing dots or
  spaces (`head`, `CONFIG`, `HEAD.`, `.git `), since git finds them that way on exFAT drives and case-insensitive
  folders. When `core.hooksPath` names the project folder itself, files there named like git hooks are held too. If
  git can't read your git settings, nothing is applied until it can.
- `/apply` refuses, changing nothing, when a file it would touch has unsaved changes in your folder (in a git
  repository: it differs from the commit the copy started from; elsewhere: it changed since the copy was made), or
  when a new file would land where your folder already has one. A file that changes in the copy between being read
  and being written is not written. New files git ignores (build output) stay in the copy; outside git, Python's
  cache folders do.
- The copy stays between sessions while it holds changes you haven't applied or thrown away, and ArtyCode with the
  sandbox in that folder carries on in it (`--continue` finds the conversation, as the copy's path doesn't change).
  A copy with no changes left is made again from your folder at the next start. A project you trusted is trusted in
  its copy too while their `.arty` setup is the same, and a permission rule you save for the project goes into your
  folder's `.arty/settings.json` and its copy.
- Helpers can't take their own worktree from a copy (their changes would skip `/diff` and `/apply`).
- `"sandboxReview": false` in your own `settings.json` (a project's settings can't) makes the sandbox work directly in
  your folder as before, with the warning above; `--sandbox-review` works in a copy whatever that setting says. A
  project that holds ArtyCode's state folder (your home folder, say) can't be copied, so the sandbox works directly
  there and says so. Editors (`arty acp`) and Windows use the sandbox directly in the folder.
