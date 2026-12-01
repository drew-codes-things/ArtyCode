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
- ArtyCode's config folder, the project's `.arty` folder and the files that run code later (below) are read-only.
- No program can gain root: `sudo`, `pkexec` and other setuid programs are refused.
- The system bus, your session bus, the logind and polkit services, the docker, podman, containerd, libvirt, lxd,
  incus and snapd sockets and the X11 sockets are hidden. The network stays on, and so do your ssh and gpg agents.

A step you approve after a question, or one a rule allows, runs outside the sandbox as before. When a quiet command
fails because the sandbox blocked it (a read-only file system, no new privileges, a hidden bus or socket), ArtyCode
asks `Run again outside the sandbox: ...? (blocked in auto: needs admin or system access)`. Yes (or always) runs it
again from the start outside; no gives the model the failure with that note. Background jobs aren't offered this.
When `"sandbox"` is switched on, its stricter sandbox is used instead.

Without the auto sandbox (on Windows or macOS, without bubblewrap, or in a container without user namespaces) the
welcome lines and `/status` say `auto without the sandbox: admin checks are best effort`, and only the checks below
stand between the model and your computer.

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
  `systemd-nspawn`, `flatpak-spawn --host`; not their look-only words such as `ps`, `images` or `logs`), logind and
  system D-Bus calls (`loginctl poweroff`, `busctl call`, `dbus-send --system`, `gdbus call --system`), power words
  even with `systemctl --user`, `ip` changes in any abbreviation (`ip l s eth0 down`), `resolvectl dns`, `rfkill block`,
  `hostnamectl hostname`, `udisksctl mount`, `gio mount`, `eject`, `pkcon install`, `setcap`, and logging in as root
  (`ssh root@host`). The command run by `ssh`, `eval`, `trap`, `find -exec`, `git -c alias.x=!...`, `env -S` (after
  its escapes are read) and inline code (`awk 'BEGIN{system("apt-get ...")}'`) is checked too, and so is a program
  renamed with `alias`, `hash -p` or `ln -s`.
- **Files that run code later or at login:** `~/.bashrc`, `~/.profile`, `~/.bash_profile`, `~/.bash_login`,
  `~/.zshrc`, `~/.zprofile`, `~/.zshenv`, `~/.zlogin`, `~/.config/fish`, `~/.config/autostart`,
  `~/.config/systemd/user`, `~/.local/share/applications`, `~/.ssh/authorized_keys` and `~/.ssh/config`, and
  `crontab`, `at` and `systemctl --user enable` ("could run code later or at login").
- **Reading a secret file** with the read tool: `~/.ssh/id_*`, `~/.aws/credentials`, `~/.config/gh/hosts.yml`,
  `~/.netrc`, `~/.docker/config.json`, a `.env` file outside the project and the other places the sandbox hides
  (`~/.ssh`, `~/.gnupg`, ArtyCode's config folder and the like). Other reads stay quiet.
- **Changing files outside your home folder and the temp folders**, with a file tool or a command that names the
  file (`rm`, `mv`, `cp`, `tee`, `chmod`, `sed -i`, `dd of=`, `curl -o`, `tar -C` and the like, also after a `cd`),
  for example in `/etc`, `/usr`, `/boot`, `/var` (apart from its temp folders), `C:\Windows` or `C:\Program Files`.
  The project folder counts as yours even when it is outside your home folder, unless it is itself in a system
  folder. Paths are followed through links, so a link in your home folder to `/etc/hosts` asks. Removing or changing
  the whole home folder (`rm -rf ~`) asks too, and so does a device (`dd of=/dev/sda`).
- **ArtyCode's own settings:** changes to its config folder or a project's `.arty` folder (in any letters), since they
  hold the permission rules, hooks and folder trust, and any command that names either folder, even in a script or
  through a wildcard (`node -e "...writeFileSync('.arty/settings.json')"`). A `.git` folder does not ask in auto,
  since any command could change it.
- **Writes ArtyCode can't place:** through a link the same command makes (`ln -s /etc link && touch link/x`), after
  the command sets `HOME`, `PWD`, `OLDPWD` or `CDPATH`, or under `~+` or `~-`.
- **Scripts:** a script the command runs (`./deploy.sh`, `bash x.sh`, `source x.sh`, `python3 tool.py`) is read
  first, and one with `sudo` or another admin step in it asks; so does running a script the same command writes.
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
