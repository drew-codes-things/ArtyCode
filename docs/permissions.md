# Permissions

[Back to the README](../README.md)

## Answering a question

Each question lists its answers under it, one per line with its key, then asks `Choose y, a or n:`. Answer **y**
(yes), **a** (yes, and don't ask again for this until you quit) or **n** (no). After **n** typed here, ArtyCode asks
`What should Arty do instead?`: what you write goes to the model with the refusal, so it changes course instead of
stopping, and Enter on its own just says no. "Always" lasts until you quit: for edits it covers every edit, for a
command the program and its subcommand words, which the question names (`Yes, and don't ask again for
\`python3 -m pytest\` commands until you quit`), so `python3 -m pytest -q`, `python3 -m pytest 2>&1 | tail -40` and
`python3 -m pytest | grep -E "FAILED|ERROR"` are covered too. A package runner is remembered together with its package (`npx eslint`, `pipx run black`, `uvx ruff check`), so it never covers a different package; one that picks the package through an option (`npx -p`, `npx --package`, `npx -y`, `pipx run --spec`, `uvx --from`) is only remembered exactly. A remembered or saved `gh` command never covers the same command opening a browser, writing a file, watching, naming a host other than github.com, or a `--jq`/`--template` filter that reaches environment variables, modules or inputs, so a yes to `gh pr view` is not a yes to `gh pr view --web`. A command whose words decide what it touches or runs
(`rm`, `mv`, `cp`, `curl`, `sudo`, `env`, `xargs`, `sed`, `find`, `python -c` and the like), one that starts another
program (`systemd-run`, `stdbuf`, `xvfb-run`, `strace`, `timeout`, `nice`, `uv run --with ...` and the like), one that
runs a script or a command through an option (`make`, `cmake`, `tar`, `zip`, `vim`, `emacs`, `less`, `man`, `tmux`
and the like), a PowerShell command that changes, fetches, stops or launches (`Remove-Item`, `Set-Content`,
`Tee-Object`, `Invoke-WebRequest`, `Start-Process`, `Invoke-Expression`, `Import-Module`, `Add-Type`, `Set-Alias` and
their aliases, in any letters and also behind a module name such as `Microsoft.PowerShell.Utility\`), one that
starts with a shell keyword (`if`, `then`, `do`), or one with `$`, backticks, `(`, `<`, a `#` comment or output written
to a file is only ever remembered exactly, as before. A prefix rule for such a program or keyword in the settings is not
followed as an allow rule (it would cover any command); as a deny rule it still forbids. In a trusted project there is also
**s** (save as a project rule): the answer is written to `.arty/settings.json` as an allow rule (below), for a command
as `run_command(python3 -m pytest:*)`, for that file, that site or that tool, so later sessions don't ask either. When
no rule fits, **s** lasts the session like **a**. When there's no terminal to ask in (piped input), anything that needs an OK is refused.

## Permission modes

`--permission-mode` (or `/mode` in the chat) sets how much is asked: `default`; `auto-edit` (edits inside the project
without asking, apart from `.arty` and `.git` folders); `auto` (below); `plan` (look and plan only, nothing changed or run; `/plan` switches it; when the model has a plan it
presents it with the `present_plan` tool and you answer **y** to approve it, so plan mode ends and the work carries on
in `default`, **a** to approve it and carry on in `auto-edit`, **u** to approve it and carry on in `auto`, **f** to save it and build it in a fresh conversation (see [Plan, then a fresh build](usage.md#plan-then-a-fresh-build)), or **n** to keep planning, with what should change); `allow-all` (nothing asked,
apart from a command ArtyCode can't read, such as one with `$` or a wildcard where the program's name goes; only for a
folder you can throw away). **Shift+Tab** moves on to the next mode, keeping what you have typed: default,
auto-edit, auto, plan, then default again. allow-all is never reached with Shift+Tab, only with `/mode allow-all` or the flag.
The footer, the prompt and `/status` show `auto` and `allow-all` in the warning colour.

### Auto mode

In `auto` ArtyCode never asks. Nothing waits for an answer: sudo, administrator rights, a write outside the project, a
container, a download that is run straight away, all of it is tried without a question. When there is an auto sandbox
(below), every command runs inside it, and what the sandbox blocks is reported back to the model as blocked, never run
again outside it (below). With a sandbox the file tools change only what a sandboxed command could change (the
project and the temp folders), and even there leave alone files that need administrator rights, files that run code
later (start files, git hooks and settings, autostart entries, the `PATH` folders in your home) and ArtyCode's own
settings: the call is refused with a message saying so, not asked about. The other things that stop a
call are the ones that were never questions: deny rules, hooks, folder trust and the files ArtyCode keeps
append-only. An [ask rule](#permission-rules) can't ask in auto, so a call it covers is refused and the model is told
why; an allow rule never lets auto change what it leaves alone, and never lets a command out of the sandbox. To run a
blocked command yourself, type it at the prompt after `!`; to let the model run commands outside the sandbox without
questions, use `allow-all`, not `auto`. In `default`, `auto-edit`, `plan` and `allow-all` nothing
changed. Use `auto` only in a project you would let the model work in unattended.

ArtyCode still reads each command for elevation, but no longer to decide where it runs: every command runs inside the
auto sandbox when there is one, so one that needs elevated rights fails there (no program can gain root in it) and is
reported as blocked, with the reason, when it ends with an error. What counts as elevation:

- Running as another user or as administrator anywhere in the command (after `|`, `&&`, `;`, inside `bash -c`, behind
  `env`, `xargs`, `timeout`, in `$( )` or backticks, in inline code, behind an `alias` or a link): `sudo`, `su`,
  `doas`, `pkexec`, `run0`, `runuser` and the like, and on macOS `osascript` with `administrator privileges`.
- Polkit routes to root (`systemd-run` for a system unit, `machinectl shell`, system-bus calls that start or stop a
  unit) and root-equivalent containers (`--privileged`, host namespaces, devices, extra capabilities, a bind mount of
  a sensitive host folder).
- Root over ssh, including a host whose ssh settings log in as root.
- Downloading code and running it in the same command.
- A `sudo` look-alike planted on `PATH` or defined as an alias or function.
- On Windows: `runas`, `Start-Process -Verb RunAs`, encoded commands, the registry keys programs that raise their own
  administrator prompt read, services, drivers, boot settings, and writes under `Program Files` or `Windows`.
- A script the command runs that has an elevation in it, and a program that can't be told from its name.
- Changes to ArtyCode's own settings (the project's `.arty` folder and ArtyCode's config folder).

On Linux with bubblewrap (`bwrap`), every command runs in the **auto sandbox**, so the operating system holds the line
as well. `bwrap` itself is found once, when ArtyCode starts, and only in a `PATH` folder your account can't change
(such as `/usr/bin`) and only when your account can't change the `bwrap` file itself either, so a `bwrap` written
into a project's `.venv/bin` is never used; if the one found disappears,
each command stops with a message saying so instead of running outside. The sandbox `"sandbox"` switches on uses the
same `bwrap`.

- `/` is read-only, and so is your whole home folder, your own caches included (`~/.cache`, `~/.npm`, `~/.cargo`,
  `~/go`, `~/.gradle`, `~/.m2`). Only these are writable: the project, the temp folders (`/tmp`, `/var/tmp`,
  `/dev/shm` and `TMPDIR`), a fresh empty `XDG_RUNTIME_DIR`, and the project's own private cache folder (below).
  Drives mounted inside the project or a temp folder are writable; drives mounted anywhere else are read-only. A
  write anywhere else in your home folder (`pip install --user`, `npm install -g` into your home, `~/.local/bin`,
  `~/.config` and the other dotfiles, `git config --global`, other repositories, your caches) fails with "Read-only
  file system" and is reported as blocked (below). When the project is your home folder or holds it, the auto sandbox
  is switched off and `/status` says why.
- Sandboxed commands get their own caches. ArtyCode keeps one cache folder per project in
  `$XDG_STATE_HOME/arty-cli/auto-caches/<project name>-<hash of its path>` (`~/.local/state/arty-cli/...` by
  default), outside your own caches, keeps it between sessions so later builds are fast, and points the tools at it
  only inside the sandbox: `XDG_CACHE_HOME`, `PIP_CACHE_DIR`, `UV_CACHE_DIR`, `POETRY_CACHE_DIR`, `PRE_COMMIT_HOME`,
  `npm_config_cache`, `YARN_CACHE_FOLDER`, `BUN_INSTALL_CACHE_DIR`, `DENO_DIR`, `GOMODCACHE`, `GOCACHE`, `CARGO_HOME`
  (so cargo's registry, git checkouts and `bin` are private too), `GRADLE_USER_HOME`, `COMPOSER_CACHE_DIR`,
  `NUGET_PACKAGES`, `CCACHE_DIR`, `SCCACHE_DIR`, `ZIG_GLOBAL_CACHE_DIR`, `PUB_CACHE`, `COURSIER_CACHE`,
  `CONDA_PKGS_DIRS`, and `-Dmaven.repo.local` added to `MAVEN_OPTS`. Caches hold code that runs later (a `uv` tool
  environment that `uvx` starts as an MCP server, a crate's build script, a Go module, a jar), so nothing ArtyCode
  runs outside the sandbox ever uses the private ones: MCP servers, hooks, the linter outside
  the sandbox and your own shell all get your normal environment and your own caches, which the sandbox can't
  write. The cost: the first build in auto downloads its dependencies again, an offline build in auto needs the
  private cache filled once, and settings kept inside a tool's home (`~/.cargo/config.toml`, `~/.gradle/gradle.properties`)
  are not seen in auto. The pnpm store is not moved, so it stays read-only in auto. Delete a project's folder under
  `auto-caches` to start it again.
- Inside the project, ArtyCode's own `.arty` folder is read-only, and so are the git folders: in every git folder in
  reach, `hooks`, `info`, `worktrees`, `config`, `config.worktree`, `commondir`, `gitdir` and
  `objects/info/alternates`, plus every `.git` file found in the project (a submodule's, a worktree's, or a
  `--separate-git-dir` one). The git folders in reach are worked out by reading `.git` files and `commondir` without
  running git: every `.git` folder or file from the project up to `/` (not just the nearest, so a `.git` file
  planted in the project can't hide the enclosing repository), the ones found when the session started (kept for the
  whole session), and every repository found inside the project, nested repositories, submodules and bare ones
  included. A link in the project that leads into a temp folder or ArtyCode's private cache (places the sandbox can
  write outside the project) is followed, so a repository made there and linked in counts as one inside the project,
  even when the link was made first and the repository later. A folder with more than 2,000 entries is not searched,
  and the status line warns about it. For such a folder reached through a link (a crowded `/tmp`, say) the names in
  it are remembered (up to 200,000) and every name that appears later is searched. A crowded folder that appears
  inside a folder already being watched (one made by a command, say) is searched in full. The folders already in a
  crowded link target when it is first seen are watched too: when one of them changes it is searched in full, so a
  repository made in it, in a new folder inside it, under its name after it was removed, or by moving a `.git` into it
  is found and put back like any other, whether the link is new or was there before ArtyCode started. Not covered: a
  repository made deeper inside a folder that was already in such a target when it was first seen, while the folder
  directly inside the target that holds it (`old` in `old/deep/D`) has not changed since; and, past 200,000 folders searched in all, the folders not reached (the
  status line keeps warning). A link made, pointed somewhere else, whose missing target was made, or whose folder
  grew past 200,000 names during the session, that leads to a temp folder itself or to a folder the search could not
  fully cover, counts as a change that can run code later: it is put back (moved aside, with a note), since what was
  in that folder before can't be told apart from what the command made. A linked worktree's `config.worktree` outside the project is read-only with the rest of your home folder.
  Every folder between the project or a temp folder and one of these places is mounted onto itself, so it can't be
  renamed or replaced (`mv .git .old` fails with "Device or resource busy"). Because the project's git settings are
  read-only, `git config core.autocrlf false` and `git remote add` fail in the sandbox and are reported as blocked
  (below); so does `git commit` in a linked worktree or a `--separate-git-dir` project whose git folder sits elsewhere
  in your home folder.
- ArtyCode's own settings and code are read-only even when they sit in a temp folder: its config folder (from
  `XDG_CONFIG_HOME`, and `~/.config/arty-cli` as well) and its install (its virtual environment and the folder its
  code is loaded from), each by its real path. When one of them is reached through a link in the project or a temp
  folder, a command could swap the link, so the auto sandbox is switched off and commands run directly, as they do without one;
  `/status` names the link.
- The start-file reader below is still used inside the writable places: a file a start file names, a folder it
  sources from or reads with a wildcard, and the folder it has to stop in are read-only when they sit in the project
  or a temp folder. Nothing is made in your home folder for this any more; auto mode makes only `~/.config/arty-cli`
  and the project's private cache folder.
- No program can gain root: `sudo`, `pkexec` and other setuid programs are refused.
- `/run` is a fresh empty folder apart from the resolver files, so the system bus, your session bus, logind, polkit,
  cups, avahi, the gpg agent and the other services there can't be reached. The docker, podman, lxd and incus sockets
  elsewhere, the X11 sockets in `/tmp`, the display cookies (`~/.Xauthority`, `XAUTHORITY`, `~/.ICEauthority`), the
  ssh agent's socket wherever it is, and the gpg agent's sockets in `~/.gnupg` and `GNUPGHOME` are hidden too: an agent runs outside the sandbox and starts programs for you (the gpg
  agent its pinentry), so it would be a way out. Signing with gpg and git over ssh with a key that lives only in the
  agent fail inside the sandbox and are reported as blocked; run them yourself with `!`.
- The network stays on. `/dev/dri`, `/dev/nvidia*`, `/dev/kvm`, `/dev/fuse` and `/dev/bus/usb` are passed in when
  they exist. The microphone, speakers and cameras (`/dev/snd`, `/dev/video*`) are left out, so a quiet command can't
  record; set `"autoSoundAndCamera": true` in your personal settings to pass them in.
- Secret-looking variables (names with `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASS`, `AUTH`, `DSN`, `WEBHOOK` and the
  like, and `DATABASE_URL`), the agent and
  session bus variables, and `DISPLAY`, `XAUTHORITY`, `WAYLAND_DISPLAY` and `KONSOLE_DBUS_*` are left out of the
  environment (a command that needs a display fails with "cannot open display" and is reported as blocked), apart from `GPG_TTY`, `GNUPGHOME`, `GH_TOKEN` and
  `GITHUB_TOKEN`, so `git push` over https and `gh` keep working. `~/.ssh` is readable, since git over ssh needs the
  keys, but not writable.
- Each command has its own process list, so it can't see or reach other processes. When the command returns, its
  whole process list ends with it: anything it left running with `&`, `nohup`, `setsid` or a double fork is stopped,
  and the model is told to start servers with `background: true` instead. A background job lives only while ArtyCode
  tracks it (`stop_command`, leaving auto and ending the session stop it), and runs beside later tool calls on
  purpose, so a dev server stays up. ArtyCode's own checks outside the sandbox therefore never read anything the
  sandbox can write: their programs, the ssh settings they read and the browser's profile all sit where a quiet
  command can't change them. Before anything runs outside the sandbox while background jobs are running (an edit with
  `write_file`, `edit_file`, `multi_edit` or `notebook_edit`, and `undo_edits`), every job is paused (SIGSTOP) until the work outside finishes, and then
  carries on. The pause takes every process in the job's own process list (found by its pid namespace, so a process
  that left the job's tree is still found), checks the state of every thread of each, and counts the pause as done
  only when every thread is stopped or has exited (a job whose main thread exited while another thread runs is
  stopped too). If the jobs can't be paused, nothing is run outside. MCP servers, and anything they start, run outside the sandbox and are not paused: they
  come from your configuration, not from a sandboxed command.
- The file tools never follow a link that a sandboxed command could have made. They write the path as the model gave
  it, opening each folder on the way from the project folder (or from `/` for a path outside it) without following
  links and writing a new file beside the old one before renaming it into place, all relative to the folder already
  opened. A link on the way in any place a sandboxed command can write (the project, a temp folder, the private
  caches, the runtime folder) stops the write with an error that names the real path; a link elsewhere (`~/.config`
  pointing into a dotfiles folder) is followed, since a sandboxed command can't change it. After the walk, the folder
  actually held is checked against the folder expected (on Linux), so a folder swapped or moved while the write is under way
  makes it fail with nothing written.

Every command runs inside the sandbox, and one the sandbox blocked is reported, never run again outside it. Every
helper the model starts for an auto session runs its commands in the same sandbox and never asks. The explorer and
read-only helpers also refuse, without a question, to look outside the project or to run git where the repository's
settings name a program for git to run. A custom helper that may change files runs in auto like the session itself:
its file tools keep to the same places, but it reads files anywhere the session can, `~/.ssh` included. ArtyCode's own helpers also keep out of reach of what a quiet command writes: the linter it runs after an edit runs inside the auto sandbox, and
otherwise (the linter without a sandbox, `notify-send`, the `git` behind `/review`, the git check of look-only commands,
the watch's own git and `ssh -G`) programs are taken only from `PATH` folders outside your home folder, the temp
folders, the project and the current folder, which your account can't change (so a project's `.venv/bin` or a
direnv `PATH_add bin` is never used), plus ArtyCode's own environment when it is not inside the project. Every link
on the way to the program is followed and the folder holding each link must pass the same test, so no link on the
way can be changed by your account; the program is then run by the path that was checked, so a program that reads
its own name (a snap command, a busybox-style program) still works. The headless browser behind the page check is found the same way (the `ARTY_BROWSER` setting
names it outright), and its profile and the pictures it shrinks are kept in `XDG_RUNTIME_DIR/arty-cli-browser`
(hidden in the sandbox) or ArtyCode's own config folder. MCP servers and hooks run the programs you named, found on your `PATH` as usual; your
home `PATH` folders are read-only in the sandbox.

With your home folder read-only, the watch below is a second layer: it mostly sees the few watched places that sit
in the project or a temp folder, and what something outside the sandbox (an MCP server, a hook) changed.

Before the first sandboxed command ArtyCode notes the files that run code later, the `PATH` folders in your home
folder, the Python user site's `.pth` and `.py` files and its top-level packages, and the `hooks`, `info/attributes`
and program settings in `config` of every git folder in reach (nested repositories, submodules and bare repositories
included). After each command, at the start and end of every step while a background job runs, when a request ends
and when ArtyCode exits, whatever differs from that baseline is put back without a question, so a change that plants a
`sudo` look-alike, touches a file that runs code later, changes a program on `PATH` or makes a new repository whose
settings name a program for git to run never waits for you to run it outside the sandbox. The note names it, says it
was blocked by the auto sandbox and put back, and says where the changed versions are kept, so the model can tell you
to make it yourself with `!command` or in `allow-all`. A hook or git setting written by an ordinary tool
(`pre-commit install`, a hooks path set by a package manager) is put back the same way. Repositories
made after the session started are looked for again before each sandboxed command, so their hooks and settings are
read-only from the next command on. The watch only puts back files of git folders that were in reach when the session
started or that sit inside the project: a `.git` file a command writes that points at another repository's git folder
never makes ArtyCode move anything in that repository. The same holds for a `commondir` a command writes into a git
folder that names a folder outside the project: that `commondir` is put back, and nothing in the folder it named is
moved. If you leave auto while a job is still being watched, the question
`Keep this change? (y/N)` is asked as in the other modes. No or Enter puts the change back (moving the new version into
`put-back` in ArtyCode's config folder, the last 20 are kept). When a change can't be put back (a folder on the way
was swapped for a link, say), the note and the notice name it; in auto they say it will be put back again at the next
request, where it is tried again, and in the other modes that it will be asked about again.

When a sandboxed command fails with a message that looks like a sandbox block (a read-only file system, a busy mount
point, a hidden bus or socket, `no new privileges`), or fails and needs elevated rights, ArtyCode never runs it again
outside the sandbox. Its result ends with `[blocked by the auto sandbox; not run outside. Tell the user they can run
it outside the sandbox by typing it at the prompt after ! (as !command) or by switching to allow-all]` (with the
elevation reason when there is one), so the model reports what was blocked, and how you can run it, instead of trying
another way round it. A command that prints a block
message on purpose gains nothing: it has already run once, in the sandbox, with secret-looking variables left out.
When `"sandbox"` is switched on, its stricter sandbox is used instead.

Without the auto sandbox (on Windows or macOS, without bubblewrap, in a container without user namespaces, or with
a protected place reached through a link) the welcome lines, `/status` and every switch into auto (Shift+Tab,
`/mode auto`, approving a plan with **u**, and the start of a `-p` run) say `auto without the sandbox: commands run
directly, nothing asks`. Auto is weaker there, because no operating system check stands behind it. Every command and
every edit, inside or outside the project, runs without a question.

Known limits of auto mode:

- The elevation checks read the command, not what a program does by itself: a `make install` target, a script
  downloaded in an earlier command, an installer that raises its own UAC prompt, or a program that calls `sudo`
  on its own is not seen through. Without `sudo`, your system still refuses a normal user's writes to its own folders,
  and Windows still raises its own UAC prompt.
- Only `run`, `create` and `volume create` are read for containers. `docker exec -u 0`, `docker compose up` with
  `privileged: true` in the compose file, and `lxc` or `incus` settings are not. On Linux their sockets are hidden in
  the auto sandbox, so these fail there and are reported as blocked; on Windows and macOS nothing stops them. A
  named volume made earlier with a host `device` is not seen through, and nor is a bind source that is a link the
  same command makes.
- A compiled AppleScript (`osascript evil.scpt`) is not read, and nor are AppleScript or Swift strings built from
  pieces; on macOS there is no auto sandbox, so those commands run directly.
- The auto sandbox shares the network with your computer, so a quiet command can reach services listening on
  `127.0.0.1` and abstract unix sockets (an X11 server, a session bus with an abstract address). ArtyCode closes the
  ways in it knows of (`~/.ssh/authorized_keys` for your own sshd is read-only, the agents' sockets and the display
  cookies are hidden), but a local service that accepts commands without a password, or an X server opened with
  `xhost +local:`, is reachable. `/dev/bus/usb` is passed in and `~/.android/adbkey`
  is readable, so a quiet command could `adb shell` into a connected phone or headset.
- A project's private caches can be changed by a quiet command, and later sandboxed builds of that project use them.
  They never run outside the sandbox.
- A file that runs later and sits in the project or a temp folder, but is not one the start-file reader names, can be
  made inside the sandbox; the watch notes it right after the command, or at the next step while a background
  job runs. The start-file reader is best effort: it reads `$HOME`, `~`, the variables above, `ZDOTDIR` set in
  `~/.zshenv`, default values, joined quotes and wildcards, and it does not run the file. A file too big to read
  (over 256 KiB) protects its own folder instead, and a sourced file that is missing protects the nearest folder
  that exists.
- Some tools report a read-only home folder in their own words. npm's `ENOENT: no such file or directory, mkdir '...'`
  (or `open '...'`) for a place in your home folder outside the writable list counts as a sandbox block and is
  reported as blocked; other wordings make the command just fail without that note. Either way you can run it
  yourself with `!`.
- A git folder without a `commondir` file can be given one inside the sandbox (git refuses an empty one, so it
  can't be made first). The watch notes it right after the command, or at the next step while a background
  job runs; until you remove it, your own `git` in a terminal
  would follow it to the other folder's settings and hooks.
- The ssh settings are read from `~/.ssh/config` and `/etc/ssh/ssh_config`; a command that names its own settings
  file (`ssh -F cfg`) is resolved against the default ones.
- An MCP server or hook whose program was never installed is looked up on `PATH` when it starts, so a quiet command
  could supply it under a new name in a `PATH` folder inside the project or a temp folder. MCP servers are not
  paused with the background jobs (above).
- A program named through something other than a plain variable, substitution or wildcard (an `eval` of a string
  built from pieces, a program name read from a file) is not caught.
- Without bubblewrap (Windows, macOS, or Linux without `bwrap`) commands are not confined, so auto runs every
  command directly. The same holds when `bwrap` is only in a folder your account can change or is a file your
  account can change, and when ArtyCode runs
  as root, since root can change every folder.
- Inside the auto sandbox your files stay readable, secret files included (only secret-looking variables are left
  out), and the network stays on, so a command could read a file and send it somewhere. ArtyCode no longer asks before
  reading `.env`, `~/.ssh` and the like in auto. Command lines shown in the receipts and logs still have secret values
  hidden.
- The list of places in your home folder that run code later is long but not complete; a program that reads its own
  start file from somewhere not listed here is not watched.
- A program that edits ArtyCode's settings without the command naming them (a script that builds the path itself)
  is not recognised as elevation; inside the auto sandbox the settings folders are read-only, which stops it.

With no terminal (`-p` or piped input) auto behaves the same: nothing is asked and everything runs.

## Look-only commands

`ls`, `cat`, `grep`, `git status`, `git diff` and the like run without a question when they stay inside the project,
also when joined by pipes or `&&` (`cat a.py | grep -n x`), as long as there is no `$`, backtick or file redirection.
Every path is read the way the shell would: `~`, `~+` and `~-`, wildcards (each match is followed through links), and
Windows backslash, drive and network paths. A wildcard that starts with a dot (`.*`, `.?`) asks, since some shells
match it to `..`, the folder above the project. Anything that reaches outside the project, or can't be read, asks first,
in plan mode and in helpers too; so does a file with more than one hard link, since another of its names may be outside.
A value glued to a short option counts as a path as well, read from each letter after the first, so `grep -fFILE`,
`file -bfFILE`, `rg -fFILE`, `du -XFILE` and `git blame -SFILE` ask when `FILE` (or a link of that name) reaches
outside the project. A word that starts with a dash is also checked as a path in its own right, so `cat -- -link` asks
when `-link` is a link that leads outside.
Program names are matched letter for letter (`CAT` is not `cat`), except on Windows and for PowerShell commands. A command also asks when it uses an option that writes, runs a program or follows
links out of the project (`rg --pre`, `find -fprint`, `find -L`, `grep -R`, `ls -L`, `du -L`, `tree -l`, `tree -o`,
`file -C`, `diff -r`, `git log --output`, `git branch -D`), and look-only git asks when the git settings of the
repository it runs in (the project, or a repository inside it reached through `cwd`) name a program git would run (an
fsmonitor, an external diff, a textconv or filter driver, a gpg program).

On Windows, PowerShell also reads the curly quotes (U+2018 to U+201E) as quote marks, the en dash, em dash and
horizontal bar as a parameter's dash, and the non-breaking space and other Unicode spaces as spaces. A command with one
of these outside quotes, or with a curly quote that would end the quoted text it sits in, can't be read: it asks (in
allow-all too) and is only ever remembered exactly. A backslash is not an escape there either: `ca\t` or `.\cat` names a
program file in a folder (which auto-edit could have written), not `cat`, so it is never look-only. Each item of a
PowerShell list (`Get-Content a.py,..\secret.txt`) and the value of a `-Name:value` parameter behind any of the dashes is
checked as a path of its own.

The GitHub CLI's look-only commands run without a question too: `gh pr view`, `gh pr list`, `gh pr diff`,
`gh pr checks`, `gh pr status`, `gh issue view`, `gh issue list`, `gh issue status`, `gh run view` (with `--log` or
`--log-failed` as well), `gh run list`, `gh release view`, `gh release list`, `gh repo view`, `gh workflow view`,
`gh workflow list` and `gh status`. The program has to be written `gh` (not `GH`, `./gh` or a path), followed straight
by those words; any other gh command asks, and so does one gh doesn't know itself, since it could be an alias or an
extension. They ask when they open a browser (`--web`, `-w`), write files (`--output`, `-O`, `--dir`, `-D`), keep
watching (`--watch`), name a host other than github.com (`-R host/owner/repo`, `-R host:port/repo`, a URL or
`git@host:` address, also behind leading dashes), have a tab, line break, non-breaking space or other unusual space, have a wildcard or `~` outside quotes (the shell would swap it for file names first), or have a
word containing `env`, `import`, `include` or `input` (the jq words for environment variables, modules and
inputs, which `--jq` passes on). `-R owner/repo` (with a space) and github.com URLs are fine. A host is looked for only
where gh takes one: a URL anywhere, `--hostname`, and the repository of `-R`/`--repo` (also inside a bundle such as
`-cR`) or of `gh repo`, where `host/owner/repo` names a host other than github.com. Other words with slashes (an API
path, a branch, a title naming a file, a jq `//`) are fine, so a yes to `gh api repos/o/r/pulls` covers
`gh api repos/o/r/issues`. Like git, they ask when the repository's git
settings name a program, and deny rules still stop them.

## Permission rules

Saved rules allow, ask about or forbid tools and commands. Put them in `settings.json` in the config folder (every
project) or in `.arty/settings.json` in a trusted project. `rules` is a list read from top to bottom:

```json
{
  "permissions": {
    "rules": [
      {"tool": "run_command", "match": "npm *", "do": "allow"},
      {"tool": "run_command", "match": "npm publish:*", "do": "ask"},
      {"tool": "write_file", "path": "secrets/*", "do": "deny"},
      {"tool": "web_fetch", "match": "https://docs.python.org/*", "do": "allow"},
      {"tool": "mcp__billing__*", "do": "deny"}
    ]
  }
}
```

Each rule has `tool` (a tool name; `*`, `?` and `[...]` work as wildcards, so `*_file` covers `read_file`,
`write_file` and `edit_file`), `do` (`allow`, `ask` or `deny`) and, if it should not cover every call of that tool, a
pattern: `match`, which is matched against the path (relative to the project), the command, the address, the list
pattern or the search words, or `path`, the same thing for the file tools (`read_file`, `write_file`, `edit_file`,
`multi_edit`, `notebook_edit`, `search`, `view_image`). `*` in a pattern also covers `/`, so `secrets/*` covers
everything under `secrets`. A pattern given with `path` (whatever the tool name, so `{"tool": "*", "path":
"~/.ssh/*"}` works), or an old-style rule for the file tools, is written the way paths are compared when it is read:
`~` becomes your home folder, `./`, doubled `/` and `name/..` are worked out (so `.//secrets/*` and
`secrets/../secrets/*` are `secrets/*`), a trailing `/` becomes `/*` (so `secrets/` covers what is in it), and an
absolute path inside the project becomes relative to it; a path outside the project, including a relative one that
climbs out with `..`, is compared as an absolute path, so `~/.ssh/*` covers your ssh keys (on Windows it is written
with `\`, the way Windows paths are compared). A path that names nothing once worked out (`.`, `./`, `secrets/..`)
stops start-up naming the file. A command pattern ending in `:*`, such as `npm test:*`, is a prefix: it matches any
command whose first words are those words. The older lists still work and mean the same as rules written in that file
before its `rules`:

```json
{"permissions": {"allow": ["run_command(npm test*)", "edit_file(src/*)"], "deny": ["run_command(rm *)", "read_file(*.env)"]}}
```

**Which rule decides.** A deny rule wins over everything, in every mode, including `allow-all`, auto and hooks, wherever
it sits in the list; the call is refused and the model is told a rule forbids it. Otherwise the last allow or ask rule
that matches decides, so in the example `npm test` runs without a question and `npm publish` asks. A trusted project's
rules are read first and your own `settings.json` after them, so your own rules have the last word. A trusted
project's allow rules do skip questions for you in that project (it is your choice to trust it); its rules can't lift
your deny and ask rules, written after them, nor the auto sandbox. What a rule does in each mode:

- `allow` skips the question in `default`, `auto-edit` and `plan` (plan mode still only looks). It never lifts
  anything that was not a question: the protected `.arty` and `.git` folders still ask, the files ArtyCode keeps
  append-only are still refused, and in auto every command stays in the sandbox and the file tools still leave alone
  what auto leaves alone (above).
- `ask` asks before the call even where the mode would not (a look-only command, a read inside the project, an edit
  in `auto-edit`, anything in `allow-all`, and also after a hook has allowed it). The question names the rule's call,
  `A permission rule in the settings asks before this: run_command(npm publish). Allow it?`; **a** covers that exact
  call until you quit. In plan mode a change is refused as usual instead. **Auto mode never asks**, so there an ask rule
  refuses the call and tells the model a rule asks first and auto doesn't ask; you can do it yourself or switch mode.
  The same holds for helpers working for an auto session.
- `deny` refuses the call.

**Commands.** Deny and ask rules are checked against each part of a chained command and against the program each part
runs, also behind a path (`/bin/rm`), a setting (`X=1 rm`), a shell keyword or a program that starts another (`sudo`,
`xargs`, `bash -c`), the program `find -exec`, `-execdir`, `-ok` and `-okdir` run, and the program `xargs` and
`parallel` start (matched as if it had an argument, so `curl *` covers `echo x | xargs curl`). On Windows the program
is matched in any letters, behind a module name, and through PowerShell's built-in aliases, so
`run_command(Remove-Item:*)` also stops `remove-item`, `ri`, `del`, `rm`, `erase`, `rd` and `rmdir` (and
`run_command(rm:*)` stops `Remove-Item`). It is still a match on the command's words, not on what a program does:
`find -delete` or a script that removes files is not caught by `run_command(rm *)`, so a command rule covers the usual
ways of running that program, not every way of doing what it does. While any `run_command` deny rule is set, a command
ArtyCode can't read through (a `$` or backtick expansion, brackets or braces, `<`, `>` into a file, a `#` comment, a
wildcard where a program's name goes, or one of the git runs and piped scripts below) is refused, because `rm$IFS-rf`
or `r$@m` would hide the denied program; while any `run_command` ask rule is set, such a command asks (and in auto is
refused). An allow rule is matched against the parsed words of each simple command, never the raw line: a chained
command or pipeline (`|`, `&&`, `||`, `;`, a new line) is allowed only when every part is, so `npm test; rm -rf ~` is
not allowed by `npm test*`. A part counts as allowed when the last rule that matches it is an allow rule, when it
matches a prefix allowed with **a**, or, after a `|`, when it is only a look-only filter (`tail`, `head`, `grep`,
`wc`, `sort`, `uniq`, or `cat` with nothing after it) that reads nothing outside the project. Nothing is allowed this
way with `$`, backticks, `(`, `<`, or output sent to a file (`2>&1` and `>/dev/null` are fine). If any part's last
matching rule is an ask rule, the whole line asks. An allow rule with a wildcard on a program that starts another
(`nice *`, `timeout *`, `env *`, `sudo *`, `xargs *`, `bash *` and the like) is not followed, like a `:*` prefix for
such a program, since it would cover any program behind it and override an ask rule for that program; a wildcard in
the program's own name that could be such a program (`n?ce *`, `[n]ice *`) counts the same. An exact allow such as
`nice -n5 npm test` still is followed, but one that ends in a wildcard, such as `timeout 60 npm test*`, now asks.

**Git and piped scripts under command rules.** While any `run_command` deny or ask rule is set, a git run counts as
one ArtyCode can't read through unless everything it is told on its own line is on a short safe list, because git can
be told there to start any program (a pager, an editor, an ssh or credential helper, a hook, an alias, a transport). A
`-c` or `--config-env` setting passes only for `color.*`, `user.name`, `user.email`, `advice.*`, `core.quotepath`,
`init.defaultBranch`, `safe.directory`, `log.date`, `log.decorate`, `log.abbrevCommit`, `log.follow` and
`format.pretty`, which only change what is shown or recorded, and for switches set off (`core.fsmonitor`,
`log.showSignature`, the signing and verifying switches and `filter.*.required` set to `false`, `no`, `off` or `0`,
and `protocol.*.allow` set to `never`). Any other setting hides programs, even a plain-looking value, since
`core.pager=less` reads `LESSOPEN` and `core.hooksPath=true` names a folder. A variable set for the run (in front of
it, behind `env` or `sudo`, or earlier on the line with `export`, `declare -x`, `typeset -x`, `set -a` or a plain
`NAME=value`) hides programs when it is git's own (`GIT_*`) or one git reads (`PAGER`, `EDITOR`, `VISUAL`, `LESS`,
`LESSOPEN`, `LESSCLOSE`, `HOME`, `XDG_CONFIG_HOME`, `SSH_ASKPASS`, `PATH`), except `GIT_TRACE*`, `GIT_INDEX_FILE`,
`GIT_DIFF_OPTS`, the `GIT_AUTHOR_*` and `GIT_COMMITTER_*` names, emails and dates, and `GIT_TERMINAL_PROMPT`; so
`GIT_DIR`, `GIT_WORK_TREE` and `GIT_ALLOW_PROTOCOL` hide programs too. So do `--exec-path`, a program given to the
subcommand (`--upload-pack`, `--receive-pack`, `--exec`, `clone -u`, `ls-remote -u`, `rebase -x`, `difftool -x`, `grep
-O`, `bisect run`, `submodule foreach`, `filter-branch`) and git started by `xargs` or `parallel`, whose options come
from the input. Writing a setting that is not on the list with `git config` (`git config alias.x '!curl x'`, `set`,
`--add`, `--replace-all`, `--global`, `--system`, `--local`, `--worktree` or `-f`) or opening the settings in an
editor (`git config --edit`) hides programs too, so a setting written and then used on the same line is caught. A run
in another repository (`-C`, `--git-dir`, `--work-tree`, after `cd`, behind `env -C` or `sudo -D`, or from `find
-execdir` in a folder that isn't known in advance) hides programs only when that repository's own settings, with the
files they include, name a program; a run in this project's repository, such as `git -C sub status`, is read like any
other, and `-C`, `--git-dir` or `--work-tree` aimed at a folder that is not a repository counts as hiding. The text
given to `bash -c`, `sh -c` or `env -S` is read the same way, and so is a part after `|` that runs its input as a
script: a shell or interpreter with no script named, also behind a program that starts another (`| sh`, `| bash -s`,
`| python3 -`, `| xargs sh -c`, `| timeout 5 sh`, `| flock ./l sh`, `| sudo -u x -- sh`), `sudo -s`, `sudo -i` and
`su` without a command, a script read from `/dev/stdin`, `/dev/fd/0` or `/proc/self/fd/0` (`| source /dev/stdin`, `|
awk -f /dev/stdin`, `| python3 /dev/stdin`), or interpreter code given with `-c` or `-e` that reads its input (`|
python3 -c '...sys.stdin...'`). Behind such a program every word is tried as the program, so while command rules are
set a piped launcher whose arguments name a shell or interpreter (`| xargs grep -l bash`) and git fed by `xargs` are
refused on purpose. The shells followed are `sh`, `bash`, `rbash`, `dash`, `ash`, `hush`, `zsh`, `ksh`, `mksh`,
`oksh`, `loksh`, `yash`, `posh`, `csh`, `tcsh`, `fish`, `elvish`, `nu`, `xonsh`, `pwsh`, `powershell` and `cmd`, also
as a `busybox` applet, and `run0` counts as a program that starts another like `sudo`. So `git -c color.ui=always
log`, `git -c user.name=x commit` and `git -C sub status` are still allowed by an allow rule such as `git *`, while
`git -c core.pager=less log` asks under an ask rule and is refused under a deny rule. `git -c core.editor=vim commit`
is refused under a deny rule on purpose: an editor is a program like any other, so set it in your own git settings
instead. With no `run_command` deny or ask rule set, none of this applies and git runs as before.

**Limits of command rules.** A deny or ask rule for a program doesn't see that program run from inside a script file
(`bash build.sh`, `python tool.py`) or by interpreter code on the line (an allow on `python *` covers `python -c` code
that runs any program, and code that reads its input in a way ArtyCode doesn't spot is not counted). It doesn't see a
program started by another program that runs its input or its arguments as commands, such as `sed e`, `awk
'{system($0)}'`, `perl -ne 'system $_'`, `sqlite3` with `.shell`, `vim -es`, `ed`, `m4`, `parallel` with no command,
or `crontab -` (which schedules it for later). It doesn't see what a variable makes a program load or run, such as
`LD_PRELOAD` or `BASH_ENV`, a repository brought in by `git submodule add` or `git clone` whose settings a later git
run uses, or a program saved in one step and started by a later, plain-looking one: a pager, hook, alias or helper
written into this project's git settings file directly (`tee -a .git/config`) and then used by `git`, or a script
written to a file and run later. A rule is checked when the command is about to run, so a background job started
earlier can change files between that check and the run. **s** saves an allow rule in the project's `allow` list,
which an ask rule in `rules` still overrides.

**Rules that can't be read.** A rule that can't be read never gives more access. A broken allow rule is skipped, with
a message at the start naming the file and the entry. Anything that might hide a deny or an ask rule stops ArtyCode at
the start with a message saying what is wrong and where, until it is fixed (this holds for your own `settings.json`
too, and is new: files that used to start with a message now stop): a `settings.json` that isn't valid JSON, a
`permissions` that isn't an object or holds a key other than `allow`, `deny` and `rules` (such as `ask`: write ask
rules in `rules`, and keys meant for other programs such as `defaultMode`), `deny` or `rules` that isn't a list
(`"deny": null` included), and a deny or ask rule (or one whose `do` can't be read) with
a missing or unknown key, an empty pattern, both `match` and `path`, or `path` on a tool that isn't a file tool. A
project's file is read only once the project is trusted.

**Rules for one editor session.** A program that starts `arty-cli acp` can add ask and deny rules for that process with
`--session-rules`; they can only tighten the saved ones (see [Using it from an
editor](editors.md#extra-rules-for-one-session)).

**Seeing the rules.** `/permissions` lists the rules in use: the deny rules first, then the allow and ask rules in the
order they apply, each with the file it came from (or `saved this session`), and in auto, when there are ask rules, a
reminder that they refuse there.
