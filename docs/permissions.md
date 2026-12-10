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
in `default`, **a** to approve it and carry on in `auto-edit`, **u** to approve it and carry on in `auto`, or **n** to keep planning, with what should change); `allow-all` (nothing asked,
apart from a command ArtyCode can't read, such as one with `$` or a wildcard where the program's name goes; only for a
folder you can throw away). **Shift+Tab** moves on to the next mode, keeping what you have typed: default,
auto-edit, auto, plan, then default again. allow-all is never reached with Shift+Tab, only with `/mode allow-all` or the flag.
The footer, the prompt and `/status` show `auto` and `allow-all` in the warning colour.

### Auto mode

In `auto` ArtyCode runs commands and edits files without asking. The only exceptions are a command that needs elevated
rights (sudo, administrator rights and the like) and a change to ArtyCode's own permission settings, which ask exactly as in the default mode, with the
reason added to the question (`Run: sudo apt install curl? (Asks even in auto: uses sudo)`). Root-equivalent routes
(a container with the host's root rights, root over ssh, polkit, a downloaded script run straight away, a planted
`sudo` look-alike) count as elevation. Nothing else asks: not a write outside the project or your home folder, not a
system tool such as `apt`, `systemctl`, `docker` or `mount` (which simply fail without elevation, so nothing is
gained), not a secret file or `.env`, not a command ArtyCode can't read. On Linux such a command runs in the auto
sandbox, and if the sandbox blocks it, running it again outside is a question (below). A change to a file that runs
code later outside the sandbox (`~/.bashrc`, `~/.profile`, git hooks and git settings, `~/.ssh`, autostart entries,
systemd user units, a program on `PATH`) asks, from the edit tools and from commands alike, since that is how a quiet
command would reach your computer later. Without the auto sandbox (Windows, macOS, Linux without bubblewrap) auto asks
before every command that is not look-only (below). Deny rules and hooks
still apply, as do folder trust and the files ArtyCode keeps append-only; MCP tools, web fetches and searches run
without a question. In `default`, `auto-edit`, `plan` and `allow-all` nothing changed.

What asks in auto:

- **Changes to ArtyCode's own settings**: any write, edit or command that changes the project's `.arty` folder or
  ArtyCode's config folder, which hold the permission rules (allow and deny lists), the hooks and the permission mode.
  That covers the edit and write tools, `>`, `>>`, `tee`, `sed -i`, `cp` or `mv` over them, `rm`, `ln`, `dd of=`,
  `curl -o`, `git -C .arty ...`, inline code such as `python3 -c "open('.arty/settings.json','w')"`, and a path built
  with a wildcard or in other letters (`.ar*/settings.json`, `.ARTY`). Reading them is free: the read tool, `search`,
  and look-only commands such as `cat`, `grep`, `head` and `ls` (a command that is not look-only and merely names the
  folder, such as `cp .arty/settings.json backup`, asks). Without this a model that was fed hostile text could grant
  itself anything.
- **Running as another user or as administrator**, anywhere in the command: after `|`, `&&`, `;` or `||`, inside
  `bash -c` or `sh -c`, behind `env`, `xargs`, `nohup`, `timeout`, `nice`, `command`, `exec`, `time` and the other
  programs that start another, behind a path (`/usr/bin/sudo`) or a quote or backslash, in `$( )` or backticks, in the
  command of `eval`, `trap`, `find -exec`, `git -c alias.x=!...`, `env -S` (after its escapes are read) and `ssh host
  ...`, in inline code that runs a program (`os.system('sudo ...')`, `subprocess.run(['sudo', ...])`, `awk
  'BEGIN{system("sudo ...")}'`), and behind a name made with `alias`, `hash -p` or `ln -s`. That is `sudo`, `sudo-rs`,
  `su`, `doas`, `pkexec`, `run0`, `sudoedit`, `gksudo`, `gksu`, `kdesu`, `kdesudo`, `pfexec`, `please`, `ksu`,
  `runuser`, `sg`, `newgrp` and the like, and on macOS `osascript` with `administrator privileges` in the wordings
  ArtyCode knows (`with administrator privileges`, `administrator privileges true`, split over two `-e` lines, or the JavaScript
  `administratorPrivileges: true`).
- **Polkit routes to root**: `systemd-run` with `--uid`, `-p User=` or without `--user` (a system unit), `machinectl
  shell`, and `busctl` (system bus unless `--user`), `dbus-send --system` or `gdbus call --system` calling a method
  that starts, stops, restarts, reloads, enables or masks a unit. `systemd-run --user` and `busctl --user` stay quiet.
- **Root-equivalent containers**: `docker`, `podman` or `nerdctl` `run` or `create` (also `container run`) with
  `--privileged`; `--pid`, `--net`, `--network`, `--ipc` or `--userns` set to `host`; `--device` or
  `--device-cgroup-rule`; `--cap-add` with anything but a small safe list (the default capabilities plus `NET_ADMIN`,
  `SYS_NICE` and `IPC_LOCK`); or a bind mount (`-v`, `--volume`, `--mount source=` or `src=`) of a sensitive host
  place: `/`, `/etc`, `/root`, `/dev`, `/proc`, `/sys`, `/boot`, `/usr`, `/bin`, `/sbin`, `/lib*`, `/run`,
  `/var/run`, the container sockets, or a folder above one of them such as `/var`. The source is normalised first, so
  `//`, `/.`, `/..` and `/etc/..` count as `/`, and a link to one of them counts too; a source made from a variable or
  substitution other than `$PWD`, `$(pwd)`, `$HOME` and `~` asks, since it could be anything. A volume whose `device`
  points at a host path asks, both in `docker volume create --opt device=/...` and in
  `--mount type=volume,volume-opt=device=/...`. A container option after the image name is read the same way, so
  `docker run alpine echo --privileged` asks too.
- **Root over ssh**: `ssh`, `scp`, `sftp` and `rsync` as root (`root@host`, `-l root`, `-o User=root`, also behind
  `bash -c` or `env`), and to a host whose ssh settings log in as root (`User root` under its `Host`). The settings
  are read the way ssh reads them: `~/.ssh/config` in the home folder of your account (not `$HOME`), then
  `/etc/ssh/ssh_config`, through `ssh -G`. Both files, and every file they `Include`, are first copied into a fresh
  folder inside ArtyCode's own config folder (read-only in the auto sandbox), the copies are checked for `Match exec`,
  and `ssh -G` reads only the copies, so a background job can't change what it reads after the check. Settings with
  `Match exec` anywhere in them ask.
- **Downloading code and running it**: a pipe from `curl` or `wget` into `sh`, `bash`, `zsh`, `dash`, `ksh`,
  `python`, `perl`, `ruby`, `node` or `php` reading the code from its input (also through `tee`, `( )` or `{ }`, or
  with `bash -s` or `python3 -`); a download in `$( )` or backticks given to `sh -c`, `bash -c`, `python3 -c`,
  `perl -e`, `eval` or run as the command itself; process substitution (`bash <(curl ...)`, `source <(curl ...)`,
  `sh < <(curl ...)`); a file the same command downloads and then runs (`curl -O .../i.sh && sh i.sh`,
  `wget ...; bash i.sh`, `source i.sh`, `./i.sh`); and in PowerShell `iex` or `Invoke-Expression` together with
  `iwr`, `irm`, `Invoke-WebRequest`, `Invoke-RestMethod` or a `WebClient` download (`irm ... | iex`,
  `iex (iwr ...)`). A download that is only read or fed to a program as data does not ask:
  `curl ... | jq .`, `curl ... | python3 -m json.tool`, `curl -O x.json && python3 tool.py x.json`.
- **A `sudo` look-alike**: a command that writes a program named `sudo`, `doas`, `su`, `pkexec` or `run0` into a
  folder on `PATH` or `~/.local/bin` or `~/bin` (`cp`, `install`, `mv`, `ln`, `>`, `tee`); a command that defines an
  alias or function with one of those names (`alias sudo=...`, `sudo() { ...; }`, `function sudo`), as it would sit
  in a shell start file; and `git config` with a value that runs one of them (`core.pager 'sudo id'`). The next time
  you type `sudo` in your own terminal, a look-alike would get your password.
- **On Windows**: the command is also read with cmd `^` escapes, PowerShell backtick escapes and quotes taken out,
  backslashes read as folder separators, Unicode dashes read as `-` and in lower case, so `r^unas`, ``Run`As`` and `'Run''As'` are seen. Then
  `runas` (also by its full path), `gsudo`, `sudo` for Windows, `psexec`, `nsudo`, `Start-Process -Verb RunAs` (in any
  letters, through `saps` or `start`, with `-Verb:RunAs`, or inside `powershell -Command "..."`), any `-Verb` or
  `.Verb =` whose value is not a plain safe verb (`open`, `edit`, `print`, `printto`, `find`, `explore`, `opennew`,
  `play`, `properties`, `openas`), so `-Verb $v` and `-Verb $("Run"+"As")` ask; options splatted into
  `Start-Process` (`Start-Process pwsh @p`); `-EncodedCommand` in the spellings ArtyCode knows (`-enc`, `-e`,
  `-ec`, `/enc`, the `:` forms, with any Unicode dash in front) and `iex` of a `FromBase64String`; a change to the keys that programs which start as
  administrator by themselves read (`HKCU\Software\Classes\ms-settings`, `mscfile`, `exefile`, `Folder\shell`,
  `Launcher.SystemSettings` and `App Paths\control.exe`), and running those programs (`fodhelper`,
  `computerdefaults`, `sdclt`, `eventvwr`); `winget` with `--scope machine`; `reg add`, `reg delete` and the PowerShell
  registry commands on `HKLM`; services and drivers (`sc` create, config, delete, start and stop, `net start` and
  `net stop`, `net user`, `net localgroup`, `New-Service`, `Set-Service`, `Start-Service`, `Stop-Service` and the other
  service commands, `pnputil`, `devcon`, `drvload`); `bcdedit`, `bcdboot`, `dism`, `diskpart`, `sfc`, `vssadmin`,
  `msiexec`, `choco`, `scoop` with `-g`, `Set-ExecutionPolicy` (not with `-Scope CurrentUser` or `Process`),
  `Enable-PSRemoting`, `Add-Computer`, `Rename-Computer`, the firewall, Defender and Windows feature commands; and a
  write under `C:\Program Files`, `C:\Program Files (x86)` or `C:\Windows` (also spelled `%ProgramFiles%`,
  `$env:ProgramFiles`, `${env:windir}`, `%SystemRoot%`) with `Copy-Item`, `Set-Content`, `New-Item`, `Remove-Item`,
  `Out-File`, `cp`, `mv`, `tee`, `>` and `>>`, or with the edit and write tools. Running a program that sits in
  `Program Files` (`& "C:\Program Files\Git\bin\git.exe" status`) or reading from there does not ask.
- **A script the command runs** (`./deploy.sh`, `bash x.sh`, `source x.sh`, `python3 tool.py`, also behind `xargs`,
  `timeout` or `env`) is read first, and one with an elevation in it asks. So does a script the same command writes
  and then runs when the command names `sudo` or another elevation word (`printf '...sudo id...' > r.sh && sh r.sh`).
- **A program that can't be told from its name**: a variable, substitution or wildcard where the program's name goes
  (`$S id`, `$(which sudo) id`, `su?o id`). It could be `sudo`. A command ArtyCode can't read at all (an unclosed quote,
  a script piped into a shell) asks only when it names an elevation word; otherwise it runs in the auto sandbox.

A word that only mentions `sudo` as text does not ask: `grep -rn sudo .`, `echo "no sudo here"`,
`git commit -m "remove sudo"`, a quoted heredoc written into a file. A command that asks and is answered **a** is
remembered like any other command. An allow rule for `sudo` is not honoured, as in the default mode.

On Linux with bubblewrap (`bwrap`), the commands that run without a question run in the **auto sandbox**, so the
operating system holds the line as well:

- `/` is read-only, and so is your whole home folder. Only these are writable: the project, the temp folders
  (`/tmp`, `/var/tmp`, `/dev/shm` and `TMPDIR`), a fresh empty `XDG_RUNTIME_DIR`, and a short list of caches that
  hold downloads rather than programs that start later. Drives mounted inside the project or a temp folder are
  writable; drives mounted anywhere else are read-only. A write anywhere else in your home folder (`pip install
  --user`, `npm install -g` into your home, `~/.local/bin`, `~/.config` and the other dotfiles, `git config --global`,
  other repositories, a new folder in `~/.cache`) fails with "Read-only file system" and gets the rerun question
  below. When the project is your home folder or holds it, the auto sandbox is switched off and `/status` says why.
- The writable caches, each only when it already exists as a real folder (not a link) and no shell start file names
  anything inside it:
  - each folder directly inside `~/.cache` (pip, uv, go-build, the browser caches and the rest), apart from
    `pre-commit` (it holds the hook environments that `git commit` runs), `pypoetry` (virtual environments),
    `node`, `ms-playwright`, `puppeteer` and `selenium` (programs fetched to be run later), the editor and shell
    folders `nvim`, `vim`, `zsh`, `fish`, `oh-my-zsh`, `zinit`, `antigen` and `antidote` (plugins they load), and any
    folder a start file sources from. Files directly in `~/.cache` stay read-only, and so does `~/.cache` itself, so
    a new folder there asks. When `~/.cache` holds more than 500 entries none of them is writable;
  - `~/.npm/_cacache` (npm's download cache; `~/.npm/_logs` stays read-only, so npm warns that it can't write its
    log);
  - `~/.cargo/registry` and `~/.cargo/git` (crates and git dependencies cargo downloaded), and cargo's lock files
    `~/.cargo/.package-cache`, `~/.cargo/.package-cache-mutate` and `~/.cargo/.global-cache`; `~/.cargo/bin` and
    `~/.cargo/env` stay read-only;
  - `~/go/pkg/mod` (Go module downloads; `~/go/bin` stays read-only);
  - `~/.gradle/caches` and `~/.m2/repository` (Gradle and Maven downloads).

  None of these holds a program your shell or desktop starts on its own, but they do hold code that a build in
  another project would compile or run: a quiet command can change a crate source in `~/.cargo/registry/src`, a Go
  module in `~/go/pkg/mod` (Go makes these read-only, but the same account can change that), a jar in
  `~/.m2/repository`, or an entry in `~/.cache/go-build`, and the next build that uses it, in any project, runs the
  changed code. This is the price of quiet builds; remove a cache folder (or the tool's whole cache) if you think a
  session did something it should not have.
- Inside the project, ArtyCode's own `.arty` folder is read-only, and so are the git folders: in every git folder in
  reach, `hooks`, `info`, `worktrees`, `config`, `config.worktree`, `commondir`, `gitdir` and
  `objects/info/alternates`, plus every `.git` file found in the project (a submodule's, a worktree's, or a
  `--separate-git-dir` one). The git folders in reach are worked out by reading `.git` files and `commondir` without
  running git: every `.git` folder or file from the project up to `/` (not just the nearest, so a `.git` file
  planted in the project can't hide the enclosing repository), the ones found when the session started (kept for the
  whole session), and every repository found inside the project, nested repositories, submodules and bare ones
  included. A linked worktree's `config.worktree` outside the project is read-only with the rest of your home folder.
  Every folder between the project or a temp folder and one of these places is mounted onto itself, so it can't be
  renamed or replaced (`mv .git .old` fails with "Device or resource busy"). Because the project's git settings are
  read-only, `git config core.autocrlf false` and `git remote add` fail in the sandbox and get the rerun question
  below; so does `git commit` in a linked worktree or a `--separate-git-dir` project whose git folder sits elsewhere
  in your home folder.
- ArtyCode's own settings and code are read-only even when they sit in a temp folder: its config folder (from
  `XDG_CONFIG_HOME`, and `~/.config/arty-cli` as well) and its install (its virtual environment and the folder its
  code is loaded from), each by its real path. When one of them is reached through a link in the project or a temp
  folder, a command could swap the link, so the auto sandbox is switched off and auto asks as it does without one;
  `/status` names the link.
- The start-file reader below is still used inside the writable places: a file a start file names, a folder it
  sources from or reads with a wildcard, and the folder it has to stop in are read-only when they sit in the project
  or a temp folder, and a cache holding one is not writable. Nothing is made in your home folder for this any more;
  the only folder auto mode makes there is `~/.config/arty-cli`.
- No program can gain root: `sudo`, `pkexec` and other setuid programs are refused.
- `/run` is a fresh empty folder apart from the resolver files, so the system bus, your session bus, logind, polkit,
  cups, avahi, the gpg agent and the other services there can't be reached. The docker, podman, lxd and incus sockets
  elsewhere, the X11 sockets in `/tmp`, the display cookies (`~/.Xauthority`, `XAUTHORITY`, `~/.ICEauthority`), the
  ssh agent's socket wherever it is, and the gpg agent's sockets in `~/.gnupg` and `GNUPGHOME` are hidden too: an agent runs outside the sandbox and starts programs for you (the gpg
  agent its pinentry), so it would be a way out. Signing with gpg and git over ssh with a key that lives only in the
  agent fail inside the sandbox and get the question below.
- The network stays on. `/dev/dri`, `/dev/nvidia*`, `/dev/kvm`, `/dev/fuse` and `/dev/bus/usb` are passed in when
  they exist. The microphone, speakers and cameras (`/dev/snd`, `/dev/video*`) are left out, so a quiet command can't
  record; set `"autoSoundAndCamera": true` in your personal settings to pass them in.
- Secret-looking variables (names with `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `AUTH` and the like), the agent and
  session bus variables, and `DISPLAY`, `XAUTHORITY`, `WAYLAND_DISPLAY` and `KONSOLE_DBUS_*` are left out of the
  environment (a command that needs a display fails with "cannot open display" and gets the question below), apart from `GPG_TTY`, `GNUPGHOME`, `GH_TOKEN` and
  `GITHUB_TOKEN`, so `git push` over https and `gh` keep working. `~/.ssh` is readable, since git over ssh needs the
  keys, but not writable.
- Each command has its own process list, so it can't see or reach other processes. When the command returns, its
  whole process list ends with it: anything it left running with `&`, `nohup`, `setsid` or a double fork is stopped,
  and the model is told to start servers with `background: true` instead. A background job lives only while ArtyCode
  tracks it (`stop_command`, leaving auto and ending the session stop it), and runs beside later tool calls on
  purpose, so a dev server stays up. ArtyCode's own checks outside the sandbox therefore never read anything the
  sandbox can write: their programs, the ssh settings they read and the browser's profile all sit where a quiet
  command can't change them. Before anything runs outside the sandbox while background jobs are running (a rerun
  you allowed, a command that asked, an edit with `write_file`, `edit_file`, `multi_edit` or `notebook_edit`, and
  `undo_edits`), every job is paused (SIGSTOP), from the rerun question until the work outside finishes, and then
  carries on. The pause takes every process in the job's own process list (found by its pid namespace, so a process
  that left the job's tree is still found), checks the state of every thread of each, and counts the pause as done
  only when every thread is stopped or has exited (a job whose main thread exited while another thread runs is
  stopped too). Once paused, the watch is checked again; if anything that runs code later changed in the meantime,
  the command is not run outside and the change is asked about. If the jobs can't be paused, nothing is run outside
  either. A command run outside that talks to a background job (`curl` to its dev server) waits until it times out,
  since the job is paused. MCP servers, and anything they start, run outside the sandbox and are not paused: they
  come from your configuration, not from a sandboxed command.
- The file tools never follow a link that a sandboxed command could have made. They write the path as the model gave
  it, opening each folder on the way from the project folder (or from `/` for a path outside it) without following
  links and writing a new file beside the old one before renaming it into place, all relative to the folder already
  opened. A link in the project or a temp folder on the way stops the write with an error that names the real path;
  a link elsewhere (`~/.config` pointing into a dotfiles folder) is followed, since a sandboxed command can't change
  it. A folder swapped for a link while the write is under way makes it fail with nothing written. A link inside one
  of the writable caches is followed like any other link outside the project; a write there needs a yes first.

Every command that did not ask runs inside the sandbox. A command runs outside it only after a question: one that
asked and was approved, or one the sandbox blocked and you then agreed to run outside. ArtyCode's own helpers also
keep out of reach of what a quiet command writes: the linter it runs after an edit runs inside the auto sandbox, and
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

With your home folder read-only, the watch below is a second layer: it mostly sees what a command run outside
after a yes changed, and the few watched places that sit in the project or a temp folder.

Before the first sandboxed command ArtyCode notes the files that run code later, the `PATH` folders in your home
folder, the Python user site's `.pth` and `.py` files and its top-level packages, and the `hooks`, `info/attributes`
and program settings in `config` of every git folder in reach (nested repositories, submodules and bare repositories
included). After each command, at the start and end of every step while a background job runs, when a request ends
and when ArtyCode exits, whatever differs from that baseline is listed in a note that ends `; kept`, so the model and
you see that, say, `~/.bash_aliases` was created. In auto a change asks `Asks even in auto: this change ... Keep this
change? (y/N)` when it plants a `sudo` look-alike (a program named `sudo`, `doas`, `su`, `pkexec` or `run0` in a
watched `PATH` folder, or a start file that gains an alias or function with one of those names), when it touches a
file that runs code later (a start file, a watched folder, `~/.ssh`, git hooks and settings, a `.pth`,
`sitecustomize.py` or `usercustomize.py` in the Python user site), when it changes a program already on `PATH`, or
when a new program in a home `PATH` folder shadows one later on `PATH` (`~/.local/bin/ls` in front of `/usr/bin/ls`).
A new program name nothing else uses, and new packages in the Python user site, are kept quietly with the note. When
an auto session ends, its background jobs are stopped before the last check, so the session never ends on a question. If you leave auto while a job is still being watched, the question
`Keep this change? (y/N)` is asked as before. No or Enter puts the change back (moving the new version into
`put-back` in ArtyCode's config folder, the last 20 are kept).

When a sandboxed command fails with a message that looks like a sandbox block (a read-only file system, a busy mount
point, a hidden bus or socket, `no new privileges`), ArtyCode asks `Run again outside the sandbox: ...?` with yes or no only, never
always. It never runs a command outside on its own because of what the command printed, since the command chooses
its own output. Outside the sandbox a command also gets your full environment, secret-looking variables included, so
that too only happens after a yes. Background jobs aren't offered this. When a question is about a program that
`PATH` finds inside your home folder, it says so (`sudo is ~/.local/bin/sudo`). When `"sandbox"` is switched on, its
stricter sandbox is used instead.

Without the auto sandbox (on Windows or macOS, without bubblewrap, in a container without user namespaces, or with
a protected place reached through a link) the welcome lines, `/status` and every switch into auto (Shift+Tab,
`/mode auto`, approving a plan with **u**, and the start of a `-p` run) say `auto without the sandbox: every command
that is not look-only asks`. Auto is weaker there, because no operating system check stands behind it: a pattern list
can't name every way to ask Windows or macOS for administrator rights. So in auto without the sandbox only look-only
commands (`ls`, `cat`, `grep`, `git status`, `git diff`, `git log` and the rest of the list below) run without a
question; every other command asks as in the default mode, with `auto without the sandbox: only look-only commands
run without a question` added, and answering **a** remembers it as usual. Test runners ask too, since they run code
the model wrote. A look-only git command asks, as in the default mode, when the repository's git settings name a
program git would run (`core.fsmonitor` and the like). Edits inside the project stay quiet; an edit outside it asks.
The elevation checks above still run first and say why: a registry key built from pieces (`'Soft'+'ware\Cla'+'sses'`),
a program that gets administrator rights by itself named anywhere in the command (`explorer.exe ...\fodhelper.exe`),
and AppleScript ArtyCode can't read in full (`run script`, a string built with `&`, a substitution, a script file or
input) say so in the question.

Known limits of auto mode:

- The elevation checks read the command, not what a program does by itself: a `make install` target, a script
  downloaded in an earlier command, an installer that raises its own UAC prompt, or a program that calls `sudo`
  on its own is not seen through. Without `sudo`, your system still refuses a normal user's writes to its own folders,
  and Windows still raises its own UAC prompt.
- Only `run`, `create` and `volume create` are read for containers. `docker exec -u 0`, `docker compose up` with
  `privileged: true` in the compose file, and `lxc` or `incus` settings are not. On Linux their sockets are hidden in
  the auto sandbox, so these fail there and running them outside asks; on Windows and macOS nothing stops them. A
  named volume made earlier with a host `device` is not seen through, and nor is a bind source that is a link the
  same command makes.
- A compiled AppleScript (`osascript evil.scpt`) is not read, and nor are AppleScript or Swift strings built from
  pieces; on macOS there is no auto sandbox, so those commands ask anyway.
- The auto sandbox shares the network with your computer, so a quiet command can reach services listening on
  `127.0.0.1` and abstract unix sockets (an X11 server, a session bus with an abstract address). ArtyCode closes the
  ways in it knows of (`~/.ssh/authorized_keys` for your own sshd is read-only, the agents' sockets and the display
  cookies are hidden), but a local service that accepts commands without a password, or an X server opened with
  `xhost +local:`, is reachable. `/dev/bus/usb` is passed in and `~/.android/adbkey`
  is readable, so a quiet command could `adb shell` into a connected phone or headset.
- The writable caches above can be changed by a quiet command, and a later build in any project uses what is in
  them. A program that keeps code it runs later in one of those caches (rather than in the folders named above) can
  be given new code quietly.
- A file that runs later and sits in the project or a temp folder, but is not one the start-file reader names, can be
  made inside the sandbox; the watch asks about it right after the command, or at the next step while a background
  job runs. The start-file reader is best effort: it reads `$HOME`, `~`, the variables above, `ZDOTDIR` set in
  `~/.zshenv`, default values, joined quotes and wildcards, and it does not run the file. A file too big to read
  (over 256 KiB) protects its own folder instead, and a sourced file that is missing protects the nearest folder
  that exists.
- Some tools report a read-only home folder in their own words (`npm install -g` into your home says `ENOENT` for
  the folder it could not make); then the command just fails and no rerun is offered, and you can run it yourself.
- A git folder without a `commondir` file can be given one inside the sandbox (git refuses an empty one, so it
  can't be made first). The watch asks about it right after the command, or at the next step while a background
  job runs, and a rerun outside is refused when it appears; until that question, your own `git` in a terminal
  would follow it to the other folder's settings and hooks.
- The ssh settings are read from `~/.ssh/config` and `/etc/ssh/ssh_config`; a command that names its own settings
  file (`ssh -F cfg`) is resolved against the default ones.
- An MCP server or hook whose program was never installed is looked up on `PATH` when it starts, so a quiet command
  could supply it under a new name in a `PATH` folder inside the project or a temp folder. MCP servers are not
  paused with the background jobs (above).
- A program named through something other than a plain variable, substitution or wildcard (an `eval` of a string
  built from pieces, a program name read from a file) is not caught.
- Without bubblewrap (Windows, macOS, or Linux without `bwrap`) commands are not confined, so auto asks before
  every command that is not look-only.
- Inside the auto sandbox your files stay readable, secret files included (only secret-looking variables are left
  out), and the network stays on, so a command could read a file and send it somewhere. ArtyCode no longer asks before
  reading `.env`, `~/.ssh` and the like in auto. Command lines shown in the receipts and logs still have secret values
  hidden.
- The list of places in your home folder that run code later is long but not complete; a program that reads its own
  start file from somewhere not listed here is not watched.
- A program that edits ArtyCode's settings without the command naming them (a script that builds the path itself)
  is not seen through by the question; inside the auto sandbox the settings folders are read-only, which stops it.

With no terminal to ask in (`-p` or piped input) an elevation is refused and the rest runs.

## Look-only commands

`ls`, `cat`, `grep`, `git status`, `git diff` and the like run without a question when they stay inside the project,
also when joined by pipes or `&&` (`cat a.py | grep -n x`), as long as there is no `$`, backtick or file redirection.
Every path is read the way the shell would: `~`, `~+` and `~-`, wildcards (each match is followed through links), and
Windows backslash, drive and network paths. A wildcard that starts with a dot (`.*`, `.?`) asks, since some shells
match it to `..`, the folder above the project. Anything that reaches outside the project, or can't be read, asks first,
in plan mode and in helpers too; so does a file with more than one hard link, since another of its names may be outside.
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

Saved rules skip or forbid questions. Put them in `settings.json` in the config folder (every project) or in
`.arty/settings.json` in a trusted project:

```json
{
  "permissions": {
    "allow": ["run_command(npm test*)", "edit_file(src/*)", "web_fetch(https://docs.python.org/*)", "mcp__notes__find"],
    "deny": ["run_command(rm *)", "read_file(*.env)", "mcp__billing__*"]
  }
}
```

A rule is a tool name, or a tool name with a wildcard pattern in brackets that is matched against the path (relative
to the project), the command, the address or the list pattern. A command pattern ending in `:*`, such as
`run_command(npm test:*)`, is a prefix: it matches any command whose first words are those words. Deny wins over
everything, including `allow-all` and hooks, and is checked against each part of a chained command and against the
program each part runs, also behind a path (`/bin/rm`), a setting (`X=1 rm`), a shell keyword or a program that starts
another (`sudo`, `xargs`, `bash -c`). On Windows the program is matched in any letters, behind a module name, and
through PowerShell's built-in aliases, so `run_command(Remove-Item:*)` also stops `remove-item`, `ri`, `del`, `rm`,
`erase`, `rd` and `rmdir` (and `run_command(rm:*)` stops `Remove-Item`). It is still a match on the command's words, not on what a program does:
`find -delete` or a script that removes files is not caught by `run_command(rm *)`, so a command deny rule stops the usual
ways of running that program, not every way of doing what it does. While any `run_command` deny rule is set, a command
ArtyCode can't read through (a `$` or backtick expansion, brackets or braces, `<`, `>` into a file, a `#` comment, or a
wildcard where a program's name goes) is refused, because `rm$IFS-rf` or `r$@m` would hide the denied program. A chained command
or pipeline (`|`, `&&`, `||`, `;`, a new line) is allowed only when every part is: a part matches an allow rule or a
prefix allowed with **a**, or, after a `|`, is only a look-only filter (`tail`, `head`, `grep`, `wc`, `sort`, `uniq`,
or `cat` with nothing after it) that reads nothing outside the project. Nothing is allowed this way with `$`,
backticks, `(`, `<`, or output sent to a file (`2>&1` and `>/dev/null` are fine). An allow rule never lets plan mode
change anything.
