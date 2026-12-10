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

- `/` is read-only. The temp folders and the project are writable, and so is everything already in your home
  folder, along with drives mounted inside them. Drives mounted elsewhere (`/media`, `/mnt`, other disks) are
  read-only. The home folder itself is read-only, so a command can't add, remove or rename an entry directly in it
  (`~/.bash_profile`, `~/.zprofile`, `~/newdir`): that fails with "Read-only file system" and gets the question
  below. This is what stops a quiet command from making a start file that does not exist yet, which a login shell
  would run before any question. Making a new folder or file at the top of your home folder therefore asks.
- ArtyCode's own settings and its own code are read-only: its config folder (from `XDG_CONFIG_HOME`, and
  `~/.config/arty-cli` as well), the project's `.arty` folder, and ArtyCode's install (its virtual environment with
  its `site-packages` and `.pth` files, and the folder its code is loaded from) when they sit in your home or temp
  folders, each by its real path. A missing settings folder is made first, so it can't be made inside the sandbox.
  Every folder between your home, temp or project folder and a protected place is mounted onto itself, so it can't be
  renamed or replaced (`mv ~/.config ~/.old` fails with "Device or resource busy"). When one of these places is
  reached through a link in your home, temp or project folder (`~/.config/arty-cli` or `~/.config` pointing into a
  dotfiles folder), a command could swap the link, so the auto sandbox is switched off and auto asks as it does
  without one; `/status` names the link.
- What runs later outside the sandbox is read-only too: the start files that exist (`~/.bashrc`, `~/.profile`,
  `~/.zshrc`, `~/.bash_profile` and the rest of the watched list below, a linked dotfile at its real place), every
  file in your home folder that a shell start file names (`. "$HOME/.cargo/env"`, `\. "$NVM_DIR/nvm.sh"`,
  `eval "$(~/.local/bin/zoxide init bash)"`, `. "$HOME/.lo""calrc"`, read with `$HOME`, `~`, `XDG_CONFIG_HOME`,
  `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME` and `ZDOTDIR` when they are set, the variables set so far and
  the default-value forms `${XDG_CONFIG_HOME:-$HOME/.config}`, `${NAME-word}`, `${NAME:=word}` and `${NAME=word}`,
  carried into the files they source, eight levels deep), the folder of a wildcard a start file reads
  (`for rc in ~/.bashrc.d/*` makes `~/.bashrc.d` read-only, and makes it first when missing), a folder a start file
  loops over or sources from, and, wherever the reader has to stop, the folder it stops in: when a `source` or `.`
  line names a path that can't be worked out, the folder named before the unknown part
  (`. "$HOME/.plugins/$NAME/x.sh"` makes `~/.plugins` read-only) or, without one (`. "$PLUGIN_DIR/x.sh"`), the folder
  of the file that holds the line; past eight levels, or past 200 files, the folder of each file not read. Never the
  home folder itself, and never a folder that holds the project. A file
  that a start file sources but that does not exist yet (`[ -f ~/.config/bash/local.sh ] && . ~/.config/bash/local.sh`)
  is made empty first when it sits below the top of your home folder, so it can't be filled inside the sandbox.
  Also read-only: `~/.config/fish`, `~/.config/environment.d`, `~/.config/autostart`, `~/.config/systemd/user`, `~/.vim`,
  `~/.config/nvim`, `~/.config/starship.toml`, direnv's allow list (`~/.local/share/direnv/allow`), KDE service menus
  and the other watched folders, `~/.ssh`, `~/.gnupg` and a `GNUPGHOME` elsewhere as a whole, `~/.gitconfig` and
  the `~/.config/git` folder, and in every git folder in reach (the project's own included) `hooks`, `info`,
  `config`, `config.worktree`, `commondir`, `gitdir` and `objects/info/alternates`, the `.pth` and start-up
  files in the Python user site, and every program that is already in a `PATH` folder in your home folder. A home
  `PATH` folder that holds a link (`~/.local/bin/arty` pointing into ArtyCode's environment) is read-only as a whole,
  since a link can't be protected on its own, and so is the folder holding any link on the way to a `PATH` folder
  (`~/.local` when `~/.local/sys` points at `/usr/bin` and is on `PATH`). Some of these are made first when missing,
  whether or not the program that reads them is installed, so a background job can't make one between the command
  and the next check; they stay after ArtyCode exits. The full list of what auto mode may make in your home folder:
  the folders `~/.ssh` and `~/.gnupg` (private), `~/.config/arty-cli`, `~/.config/autostart`,
  `~/.config/environment.d`, `~/.config/systemd/user`, `~/.config/fish`, `~/.config/nvim`, `~/.config/gdb`,
  `~/.config/git`, `~/.vim`, `~/.local/share/direnv/allow` and `~/.local/share/kio/servicemenus`, a folder a start
  file reads with a wildcard or sources from when it sits below the top of your home folder, the empty file
  `~/.config/starship.toml`, and an empty file for each file a start file sources that is missing and sits below the
  top of your home folder (an empty file behaves like a missing one for a `[ -f ]` test). `~/.gitconfig` is not made:
  the top of your home folder is read-only anyway. A write to any of
  these fails with "Read-only file system" or "Device or resource busy" and can only happen after the question below.
  A project's `.envrc` stays writable; direnv runs it only once it is on the allow list. A new program name in a home
  `PATH` folder without links is fine, so `pip install --user` and `cargo install` still work without a question
  there; in a `PATH` folder that holds a link they ask, and `git config --global` and editing `~/.bashrc` ask too.
  Because the project's git settings are read-only, `git config core.autocrlf false` and `git remote add` fail in the
  sandbox and get the rerun question below. The git folders ArtyCode protects are worked out by reading `.git` (and
  `.git/commondir` when it exists) without running git; when `commondir` points somewhere else, both places are
  protected.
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
  you allowed, or a command that asked), every job and every process it started is paused (SIGSTOP), from the rerun
  question until the command outside finishes, and then carries on. Once paused, the watch is checked again; if
  anything that runs code later changed in the meantime, the command is not run outside and the change is asked
  about. If the jobs can't be paused, the command is not run outside either. A command run outside that talks to a
  background job (`curl` to its dev server) waits until it times out, since the job is paused.
- A home folder with more than 500 entries at its top would be bound one entry at a time; the auto sandbox is
  switched off instead, `/status` says why, and auto asks before every command that is not look-only.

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
(hidden in the sandbox) or ArtyCode's own config folder. MCP servers and hooks run the programs you named, found on your `PATH` as usual; the programs already in
your home `PATH` folders are read-only in the sandbox and a new one that would shadow another asks (below).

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
- A file that runs later but does not exist yet, sits below the top of your home folder and is not in a folder made
  read-only above (a file a start file names without sourcing it) can be made inside the sandbox; the watch asks
  about it right after the command, or at the next step while a background job runs. The start-file reader is best
  effort: it reads `$HOME`, `~`, the variables above, default values, joined quotes and wildcards, and it does not
  run the file, so a path built by a command (`. "$(find ~ -name x)"`) is caught only through the folder rule above.
- A git folder without a `commondir` file can be given one inside the sandbox (git refuses an empty one, so it
  can't be made first). The watch asks about it right after the command, or at the next step while a background
  job runs, and a rerun outside is refused when it appears; until that question, your own `git` in a terminal
  would follow it to the other folder's settings and hooks.
- The ssh settings are read from `~/.ssh/config` and `/etc/ssh/ssh_config`; a command that names its own settings
  file (`ssh -F cfg`) is resolved against the default ones.
- An MCP server or hook whose program was never installed is looked up on `PATH` when it starts, so a quiet command
  could supply it under a new name in `~/.local/bin`.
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
