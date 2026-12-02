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

In `auto` nothing is asked except the admin steps below, which ask exactly as in the default mode, with the reason
added to the question (`Run: sudo apt install curl? (Asks even in auto: uses sudo)`).

On Linux with bubblewrap (`bwrap`), the commands that run without a question run in the **auto sandbox**, so the
operating system holds the line and the checks below only decide what to ask about:

- `/` is read-only. Your home folder, the temp folders and the project are writable, and so are drives mounted inside
  them. Drives mounted elsewhere (`/media`, `/mnt`, other disks) are read-only.
- ArtyCode's config folder, the project's `.arty` folder, the files that run code later (below) that already exist
  (a linked dotfile's real file), the folders in your home folder that are on `PATH` (`~/.local/bin`, `~/bin`; not
  ones inside the project), `.pth` and `.py` files in the Python user site, and the `hooks` folder and
  `info/attributes` of every git folder in reach (the repository the project sits in, even when the project is a
  subfolder of it, repositories nested inside the project and submodule git folders) are read-only.
- No program can gain root: `sudo`, `pkexec` and other setuid programs are refused.
- `/run` is a fresh empty folder apart from the resolver files (`/run/systemd/resolve`, nscd, the folder
  `/etc/resolv.conf` links into) and your ssh and gpg agents, so the system bus, your session bus, logind, polkit,
  cups, avahi and the other services there can't be reached. The docker, podman, lxd and incus sockets elsewhere and
  the X11 sockets in `/tmp` are hidden too. Abstract sockets (such as X11's `@/tmp/.X11-unix/X0`) stay reachable,
  since the network is shared; X still needs its cookie, which stays hidden.
- The network stays on. `/dev/dri`, `/dev/nvidia*`, `/dev/kvm`, `/dev/fuse` and `/dev/bus/usb` are passed in when
  they exist, for GPU jobs, emulators and `adb`. The microphone, speakers and cameras (`/dev/snd`, `/dev/video*`) are
  left out, so a quiet command can't record; set `"autoSoundAndCamera": true` in your personal settings to pass them
  in.
- Secret-looking variables (names with `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `AUTH` and the like) are left out of
  the environment, apart from `SSH_AUTH_SOCK`, `SSH_AGENT_PID`, `GPG_AGENT_INFO`, `GPG_TTY`, `GNUPGHOME`, `GH_TOKEN`
  and `GITHUB_TOKEN`, so `git push` and `gh` keep working. `~/.ssh` is not hidden, since git over ssh needs the keys.
- Each command has its own process list, so it can't see or reach other processes. Anything a command leaves running
  with `&` is stopped when it finishes, and the model is told to start servers with `background: true` instead.

Before the first quiet command ArtyCode notes the files that run code later, the `PATH` folders in your home
folder, the Python user site's `.pth` and `.py` files and its top-level packages (a new package folder or a
changed `__init__.py`), the `hooks`, `info/attributes` and program settings in
`config` of every git folder in reach (`core.hooksPath`, `core.fsmonitor`, `core.sshCommand`, `core.gitProxy`,
`alias.*`, `filter.*`, `difftool.*.cmd`, `remote.*.uploadpack`, `include.path` and the like, read with
`git config --list`, which runs nothing). Repositories nested in the project are found by one breadth-first search
when the session starts, without looking inside `node_modules`, `.venv`, `venv`, `__pycache__`, `.git` or any folder
with more than 2,000 entries, and stopping after 200,000 folders. Bare repositories (a folder whose `HEAD` names a
branch or a commit and that holds `objects` and `refs`, or a `config` with `bare = true`) count as git folders too,
next to any `.git` folder inside them, and the search still walks into them apart from `objects`; so their `hooks`
and `config` are read-only and watched, and writing there asks. The list is kept for the session; before each check
only folders whose change time moved are read again (the change time can't be set back, unlike the modified time), so
a repository made later (`git init`, `git clone`, however the path was built) is found and watched. When a folder was
not searched, the Auto line in the welcome and `/status` says how many and that hooks in them are not watched; a
`.git` folder there still asks when the model writes to it with a file tool or a literal path.
That is the baseline. It only moves when you keep a change or when
a write ArtyCode asked you about and you approved lands on the very name it asked about; a watched name that is now
a link is always reported. Everything else that differs from it, whenever it happened, is reported
after each quiet command, at the start and end of every step while a background job runs, when a request ends and
when ArtyCode exits; a file made again after it was put back is reported again. The report lists exactly what was
made, changed, removed or swapped for a link and asks `Keep this change? (y/N)`. No or Enter moves the new versions
into `put-back` in ArtyCode's config folder (the last 20 are kept, and a line on screen says when older copies are
removed) and puts back what was there; yes keeps them.
With no terminal to ask in (`-p`, piped input) the change is put back and reported. The question says exactly what
putting it back will move (`will move <path> aside`). Putting back never follows a link and never moves anything
that was there before. The baseline records, for every watched place and every folder above it, whether it existed
and which folder it was. A piece above the change is moved whole only when the baseline recorded it as missing and
it is now a link, or it is a watched folder (so a new watched folder with thousands of files goes in one move, and a
link is moved without touching what it points at). Otherwise only the changed file, link or folder itself is moved,
never a folder above it. The project, the home folder, the current folder, ArtyCode's settings and any folder that
holds one of them are never moved. A folder on the way that existed before but was swapped is left alone. A
put-back that fails is shown on screen in red and is not taken in: it is asked about once more at the next request,
and in between a red line at the end of each request names what is still there and says to move it by hand or keep
it. A config
too big to read, a folder with more than 5,000 entries, more than 5,000 Python start files or more than 32 MB of
watched files counts as a change. A long list of changes shows the first 20.

Known limits of auto mode:

- Without bubblewrap (Windows, macOS, or Linux without `bwrap`) quiet commands are not confined. The admin checks and
  the static checks on what a command names are then best effort, and the Auto line says so in red.
- Inside the auto sandbox your files stay readable, secret files included (only secret-looking variables are left
  out), and the network stays on, so a quiet command could read a file and send it somewhere.
- The list of places in your home folder that run code later is long but not complete; a program that reads its own
  start file from somewhere not listed here is not watched.
- The repository search does not look inside `node_modules`, `.venv`, `venv` or `__pycache__`, nor in folders it
  reports as not searched; a repository made there is not watched, although writing to a literal `.git` path there
  still asks.
- When you approve a write to a watched file, the file is taken in as it is once the step ends. A background job
  that can already write there could swap the content between the write and the take-in, inside that one step, and
  the swapped version would not be reported.

A step you approve after a question, or one a rule allows, runs outside the sandbox as before. When a quiet command
fails with a message that looks like a sandbox block (a read-only file system, no new privileges, a hidden bus or
socket), ArtyCode asks `Run again outside the sandbox: ...? (it failed in the auto sandbox with a message that looks
like a sandbox block: "<the line>")`. Only yes or no is offered, never always. Yes runs it again from the start
outside; no gives the model the failure with a note. Background jobs aren't offered this. When a question is about a
program that `PATH` finds inside your home folder, it says so (`sudo is ~/.local/bin/sudo`). When `"sandbox"` is
switched on, its stricter sandbox is used instead.

Without the auto sandbox (on Windows or macOS, without bubblewrap, or in a container without user namespaces) the
welcome lines, `/status` and every switch into auto (Shift+Tab, `/mode auto`, approving a plan with **u**, and the
start of a `-p` run) say `auto without the sandbox: admin checks are best effort`, and only the checks below stand
between the model and your computer.

The checks:

- **Running as another user or as administrator**, anywhere in the command: after `|`, `&&`, `;` or `||`, inside
  `bash -c` or `sh -c`, behind `env`, `xargs`, `nohup`, `timeout`, `nice` and the other programs that start another,
  behind a path (`/usr/bin/sudo`) or a quote or backslash. That is `sudo`, `su`, `doas`, `pkexec`, `run0`, `sudoedit`,
  `gksudo`, `kdesu`, `runuser`, `sg`, `newgrp` and the like, and on Windows `runas`, `gsudo` and `Start-Process -Verb
  RunAs` (in any letters, through `saps` or `start`, with `-Verb:RunAs` too). A command that names one of these
  anywhere, even inside a quoted script (`python3 -c "os.system('sudo ...')"`), asks too.
- **System administration:** system package managers that change the system (`apt`, `apt-get`, `dpkg -i`, `dnf`,
  `yum`, `pacman -S`, `zypper`, `snap`, `flatpak --system`, `winget`, `choco`, `scoop -g` and the like; looking, such as
  `apt list` or `pacman -Ss`, does not ask); `systemctl`, `service` and `launchctl` (not with `--user`, and not their
  look-only words such as `status`, `show` or `list-units`); `mount`, `umount`, `mkfs`, `fdisk`, `parted` and other
  disk tools; `shutdown`, `reboot`, `poweroff`, `halt`; `useradd`, `usermod`, `passwd`, `chpasswd` and other user and
  group tools; `iptables`, `nft`, `ufw`, `netsh`, `firewall-cmd` and network changes through `ip`, `nmcli` and the like;
  `modprobe`, `insmod`, `sysctl -w`, `bcdedit`, `grub-*`, `update-grub`; `chown`; `crontab -u` for another user;
  `reg add` or `reg delete` on `HKLM`, `Set-ExecutionPolicy`, `New-Service`, `Set-Service` and the other service
  commands. Also containers and machines (`docker`, `podman`, `lxc`, `incus`, `virsh`, `machinectl`,
  `systemd-nspawn`, `flatpak-spawn --host`, `distrobox`, `toolbox`, `buildah`, `multipass`, `kubectl exec`; not
  their look-only words such as `ps`, `images`, `list` or `logs`), logind and system D-Bus calls (`loginctl poweroff`,
  `busctl call`, `dbus-send --system`, `gdbus call --system`), logging out or powering off the desktop session
  (`qdbus org.kde.Shutdown ...`, `gnome-session-quit --power-off`, `xfce4-session-logout`), power words even with
  `systemctl --user`, `ip` and `nmcli` changes in any abbreviation (`ip l s eth0 down`, `nmcli c u home`; looking,
  such as `nmcli c show`, does not ask), `bluetoothctl power off`, `resolvectl dns`, `rfkill block`,
  `hostnamectl hostname`, `udisksctl mount`, `gio mount`, `eject`, `pmount`, `pkcon install`, `setcap`, and logging
  in as root (`ssh root@host`, or an `ssh`, `scp`, `sftp` or `rsync` host alias whose `User` is root: ArtyCode runs
  `ssh -G <host>` with only your own ssh settings, inside the auto sandbox when there is one, which opens no
  connection; if your settings use `Match exec`, the user can't be known and it asks). `ssh`, `scp`, `sftp` and
  `rsync -e` with their own settings that can run programs ask too: `-F`, `-I`, or `-o` with `ProxyCommand`,
  `LocalCommand`, `PermitLocalCommand`, `Match`, `KnownHostsCommand`, `Include`, `PKCS11Provider` or
  `SecurityKeyProvider`. The command run by `ssh`, `eval`, `trap`, `find -exec`, `git -c alias.x=!...`, `env -S` (after
  its escapes are read) and inline code that runs a program (`awk 'BEGIN{system("apt-get ...")}'`,
  `os.system('sudo ...')`, `subprocess.run(['systemctl', ...])`; other text in quotes, such as
  `print('service started')`, is not a command) is checked too, and so is a program renamed with `alias`, `hash -p` or
  `ln -s`.
- **Files that run code later or at login:** `~/.bashrc`, `~/.profile`, `~/.bash_profile`, `~/.bash_login`,
  `~/.bash_aliases`, `~/.bash_completion`, `~/.bash_logout`, `~/.zshrc`, `~/.zprofile`, `~/.zshenv`, `~/.zlogin`,
  `~/.xprofile`, `~/.xsession`, `~/.xsessionrc`, `~/.pam_environment`, `~/.gitconfig`, `~/.config/git/config`,
  `~/.ssh/rc`, `~/.gnupg/gpg-agent.conf`, `~/.ssh/authorized_keys`, `~/.ssh/config`, `~/.aws/config`,
  `~/.kube/config`, `~/.npmrc`, `~/.cargo/config.toml`, `~/.gdbinit`, `~/.vimrc`, `~/.tmux.conf`,
  `~/.docker/config.json`, `~/.config/nvim/init.lua` and `init.vim`, `~/.psqlrc`, `~/.config/konsolerc`,
  `~/.config/pip/pip.conf`, `~/.config/fish`, `~/.config/autostart`,
  `~/.config/autostart-scripts`, `~/.config/systemd/user`, `~/.local/share/systemd/user`,
  `~/.local/share/applications`, `~/.local/share/dbus-1/services`, `~/.local/share/konsole`,
  `~/.local/share/bash-completion/completions`, `~/.gradle/init.d`,
  `~/.config/environment.d`, `~/.config/plasma-workspace/env` and `shutdown`, `.pth` and `.py` files and a package's
  `__init__.py` in the Python user site, every folder in your home folder that is on `PATH` (a program there would be run in place of the real
  one), the `hooks`, `config`, `config.worktree` and `info/attributes` of any `.git` folder (submodule and worktree
  folders inside it included), `git config` setting a key that runs a program (`core.hooksPath`, `core.fsmonitor`,
  `core.sshCommand`, `core.gitProxy`, `core.pager`, `core.editor`, `alias.*`, `filter.*`, `diff.external`,
  `difftool.*.cmd`, `mergetool.*.cmd`, `mergetool.*.path`, `sendemail.sendmailCmd`, `imap.tunnel`, `browser.*.cmd`,
  `submodule.*.update`, `trailer.*.command`, `protocol.ext.allow`,
  `remote.*.uploadpack`, `remote.*.receivepack`, `credential.helper`, `include.path` and the like, or
  `git config --edit`), and `crontab`, `at` and `systemctl --user enable` ("could run code later or at
  login").
- **Reading a secret file**, with the read tool or a command that names it (`cat ~/.ssh/id_ed25519`,
  `cd ~/.ssh && cat id_rsa`): `~/.ssh/id_*`, `~/.aws/credentials`, `~/.config/gh/hosts.yml`, `~/.netrc`,
  `~/.docker/config.json`, a `.env` file outside the project and the other secret places (`~/.ssh`, `~/.gnupg`,
  ArtyCode's config folder and the like). `search` and `list_files` in one of those places, or in a folder that holds
  one (your home folder), ask too ("may read secret files"). A command that is asked about only for this still runs
  in the auto sandbox once you say yes. Other reads stay quiet.
- **Changing files outside your home folder and the temp folders**, with a file tool or a command that names the
  file (`rm`, `mv`, `cp`, `tee`, `chmod`, `sed -i`, `dd of=`, `curl -o`, `tar -C`, `bsdtar -C`, `7z -o`, `cpio -D`
  and the like, also after a `cd`),
  for example in `/etc`, `/usr`, `/boot`, `/var` (apart from its temp folders), `C:\Windows` or `C:\Program Files`.
  The project folder counts as yours even when it is outside your home folder, unless it is itself in a system
  folder. Paths are followed through links, so a link in your home folder to `/etc/hosts` asks. Removing or changing
  the whole home folder (`rm -rf ~`) asks too, and so does a device (`dd of=/dev/sda`).
- **ArtyCode's own settings:** changes to its config folder or a project's `.arty` folder (in any letters), since they
  hold the permission rules, hooks and folder trust, and any command that names either folder, even in a script or
  through a wildcard (`node -e "...writeFileSync('.arty/settings.json')"`). The rest of a `.git` folder does not ask
  in auto, since any git command changes it; its `hooks` and `config` are covered above.
- **Writes ArtyCode can't place:** through a link the same command makes when the link points outside the places
  above (`ln -s /etc link && touch link/x`; a link inside the project, such as
  `ln -s ../shared node_modules/shared`, does not ask), after the command sets `HOME`, `PWD`, `OLDPWD` or `CDPATH`,
  or under `~+` or `~-`.
- **Scripts:** a script the command runs (`./deploy.sh`, `bash x.sh`, `source x.sh`, `python3 tool.py`, also behind
  `xargs`, `sudo` or `env`) is read first, and one with `sudo` or another admin step in it asks; so does running a
  script the same command writes or downloads (`curl -O .../i.sh && sh i.sh`). Making a script executable
  (`chmod +x build.sh && ./build.sh`) doesn't count as writing it.
- **A command ArtyCode can't read**, as in allow-all: a `$` or backtick, a wildcard where a program's name goes,
  brackets, process substitution (`<(...)`, `>(...)`), quoting it can't follow, a script piped into a shell or
  interpreter (`curl ... | sh`, also `bash /dev/stdin` and `/dev/fd/3`), `make -f -`, or
  `powershell -EncodedCommand`. These could hide `sudo`.

Redirections don't ask by themselves in auto. `>`, `>>`, `>|`, `2>`, `&>` and `tee` into a file in your home folder,
a temp folder or the project run without a question (`echo x > out.txt`, `make > log.txt 2>&1`,
`pytest 2>&1 | tee log.txt`), and so does `<` from a file. A target outside those places asks, and so does one
ArtyCode can't work out (`> $HOME/a`, a backtick or a wildcard in it). A heredoc (`<<EOF`, `<<'EOF'`, `<<-EOF`) is data
and its lines are not checked for `sudo`, unless it can run code: it is fed into a shell or interpreter reading its
script from its input (`bash <<EOF`, `python - <<EOF`, `xargs`, `ssh`, `awk -f -`, also behind `env` or `timeout`), or
its delimiter isn't quoted and its lines have a backtick, `$(` or `$[`. Those ask, as does a heredoc that never ends. On Windows
PowerShell redirections are not read this way yet and still ask in auto.

Everything else runs without a question: commands inside or outside the project, edits anywhere in your home folder,
web fetches and searches, and MCP tools. Deny rules still forbid, hooks still run, and the sandbox and folder trust
work as in the other modes. With no terminal to ask in (`-p` or piped input) the admin steps are refused and the rest
runs. A program or script that does admin work by itself (a `make install` target, a script file that calls `sudo`)
is not seen through; without `sudo` your system still refuses a normal user's writes to its own folders.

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
