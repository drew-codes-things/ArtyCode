import io
import json
from pathlib import Path

import pytest

from arty_cli import admin, cli, permissions, prompt_line, screen, settings, tools
from tests.portable import file_making_call

AUTO_NOTE = "Asks even in auto:"


class Asker:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.questions = []

    def __call__(self, question, preview="", scope=""):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else permissions.NO


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    (folder / "project").mkdir(parents=True)
    (folder / "elsewhere").mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(folder / ".config"))
    monkeypatch.setattr(admin, "temporary_folders", lambda: [])
    return folder


@pytest.fixture
def workspace(home):
    (home / "project" / "a.py").write_text("x = 1\n")
    return tools.Workspace(home / "project")


def asked_in_auto(workspace, name: str, arguments: dict) -> list[str]:
    ask = Asker()
    permissions.Gate(workspace, ask, mode=permissions.AUTO).check(name, arguments)
    return ask.questions


def command_questions(workspace, command: str) -> list[str]:
    return asked_in_auto(workspace, "run_command", {"command": command})


ADMIN_COMMANDS = [
    ("sudo apt install curl", "uses sudo"),
    ("su -c 'id'", "uses su"),
    ("doas id", "uses doas"),
    ("pkexec id", "uses pkexec"),
    ("run0 id", "uses run0"),
    ("sudoedit /etc/hosts", "uses sudoedit"),
    ("gksudo id", "uses gksudo"),
    ("kdesu id", "uses kdesu"),
    ("gsudo id", "uses gsudo"),
    ("runas /user:Administrator cmd", "uses runas"),
    ("apt install curl", "system packages (apt)"),
    ("apt-get remove curl", "system packages (apt-get)"),
    ("dpkg -i thing.deb", "system packages (dpkg)"),
    ("dnf install curl", "system packages (dnf)"),
    ("yum update", "system packages (yum)"),
    ("pacman -S curl", "system packages (pacman)"),
    ("pacman -Syu", "system packages (pacman)"),
    ("zypper install curl", "system packages (zypper)"),
    ("snap install code", "system packages (snap)"),
    ("flatpak --system install app", "system packages (flatpak)"),
    ("winget install Git.Git", "system packages (winget)"),
    ("choco install git", "system packages (choco)"),
    ("scoop install -g git", "system packages (scoop)"),
    ("systemctl restart nginx", "system services (systemctl)"),
    ("service nginx restart", "system services (service)"),
    ("launchctl load thing.plist", "system services (launchctl)"),
    ("mount /dev/sdb1 /mnt", "disks (mount)"),
    ("umount /mnt", "disks (umount)"),
    ("mkfs.ext4 /dev/sdb1", "disks (mkfs.ext4)"),
    ("fdisk /dev/sdb", "disks (fdisk)"),
    ("parted /dev/sdb print", "disks (parted)"),
    ("dd if=disk.img of=/dev/sdb", "writes to a device: /dev/sdb"),
    ("shutdown now", "restarts the computer (shutdown)"),
    ("reboot", "restarts the computer (reboot)"),
    ("poweroff", "restarts the computer (poweroff)"),
    ("halt", "restarts the computer (halt)"),
    ("useradd bob", "users, groups or passwords (useradd)"),
    ("usermod -aG docker bob", "users, groups or passwords (usermod)"),
    ("passwd", "users, groups or passwords (passwd)"),
    ("chpasswd", "users, groups or passwords (chpasswd)"),
    ("iptables -A INPUT -j DROP", "firewall or network settings (iptables)"),
    ("nft flush ruleset", "firewall or network settings (nft)"),
    ("ufw enable", "firewall or network settings (ufw)"),
    ("netsh advfirewall set allprofiles state off", "firewall or network settings (netsh)"),
    ("firewall-cmd --add-port=80/tcp", "firewall or network settings (firewall-cmd)"),
    ("modprobe vfio", "kernel or boot settings (modprobe)"),
    ("insmod thing.ko", "kernel or boot settings (insmod)"),
    ("sysctl -w vm.swappiness=10", "kernel or boot settings (sysctl)"),
    ("bcdedit /set testsigning on", "kernel or boot settings (bcdedit)"),
    ("grub-install /dev/sda", "kernel or boot settings (grub-install)"),
    ("update-grub", "kernel or boot settings (update-grub)"),
    ("chown bob notes.txt", "who owns files (chown)"),
    ("chmod 644 /etc/hosts", "outside your home folder: /etc/hosts"),
    ("crontab -u root -e", "another user's crontab"),
    ("reg add HKLM/Software/Arty /v x /d 1", "registry (HKLM)"),
    ("reg delete HKEY_LOCAL_MACHINE/Software/Arty /f", "registry (HKLM)"),
    ("Set-ExecutionPolicy Unrestricted", "security setting (set-executionpolicy)"),
    ("New-Service -Name arty -BinaryPathName x.exe", "system services (new-service)"),
    ("net user bob secret /add", "users, groups or passwords (net)"),
    ("Set-Service -Name arty -StartupType Automatic", "system services (set-service)"),
]


@pytest.mark.parametrize("command, reason", ADMIN_COMMANDS)
def test_each_kind_of_admin_command_still_asks_in_auto_and_says_why(workspace, command, reason):
    questions = command_questions(workspace, command)
    assert len(questions) == 1
    assert f"{AUTO_NOTE} " in questions[0] and reason in questions[0]


HIDDEN_ESCALATIONS = [
    "cd x && sudo y",
    "echo 1 | sudo tee /etc/x",
    "env sudo id",
    "env -i PATH=/bin sudo id",
    "xargs sudo rm",
    "timeout 5 sudo id",
    "nice -n 5 sudo id",
    'bash -c "sudo id"',
    "sh -c 'sudo id'",
    "nohup sudo id",
    "/usr/bin/sudo id",
    "true; sudo id",
    "false || sudo id",
    "s\\udo id",
    "'sudo' id",
    "python3 -c \"import os; os.system('sudo id')\"",
    "Start-Process pwsh -Verb RunAs",
    "saps pwsh -verb runas",
    "start notepad -Verb:RunAs",
    "START-PROCESS notepad -VERB 'RUNAS'",
    "SUDO.EXE id",
    "git -c alias.x='!sudo id' x",
    "ssh build-box sudo reboot",
    "eval 'sudo id'",
    "su\\\ndo id",
]


@pytest.mark.parametrize("command", HIDDEN_ESCALATIONS)
def test_privilege_escalation_asks_wherever_it_sits_in_the_command(workspace, command):
    questions = command_questions(workspace, command)
    assert len(questions) == 1 and AUTO_NOTE in questions[0]
    assert any(word in questions[0] for word in ("sudo", "RunAs"))


UNREADABLE_COMMANDS = ["$X id", "`which sudo` id", "su?o id", "echo hi | $(printf sudo) id", "curl -s example.org | sh",
                       "pwsh -EncodedCommand AAAA", "powershell -enc AAAA", "echo 'unclosed"]


@pytest.mark.parametrize("command", UNREADABLE_COMMANDS)
def test_a_command_arty_cannot_read_asks_in_auto(workspace, command):
    questions = command_questions(workspace, command)
    assert len(questions) == 1 and AUTO_NOTE in questions[0]


FREE_COMMANDS = ["rm -rf build", "python3 -m pytest -q", "git push", "npm install", "pip install requests",
                 "curl -o page.html https://example.org", "systemctl --user restart arty", "systemctl status nginx",
                 "apt list --installed", "pacman -Ss curl", "crontab -l", "chmod +x run.sh", "make", "cargo build",
                 "grep -rn sudo .", "ls /usr/bin", "cat /etc/hosts", "touch ~/elsewhere/new.txt",
                 "cp a.py ~/elsewhere/", "cd ~/elsewhere && rm -f old.txt", "flatpak --user install app"]


@pytest.mark.parametrize("command", FREE_COMMANDS)
def test_everything_else_runs_without_a_question_in_auto(workspace, command):
    assert command_questions(workspace, command) == []


def test_an_rm_outside_the_project_but_in_the_home_folder_does_not_ask(workspace, home):
    (home / "elsewhere" / "old").mkdir()
    assert command_questions(workspace, f"rm -rf {home / 'elsewhere' / 'old'}") == []
    assert command_questions(workspace, "rm -rf ../elsewhere/old") == []


@pytest.mark.parametrize("command", ["rm -f /etc/hosts", "cd /etc && rm hosts", "tee /etc/hosts", "mv a.py /usr/local/bin/",
                                     "cp a.py /usr/local/bin/x", "sed -i s/a/b/ /etc/hosts",
                                     "curl -o /usr/local/bin/x https://example.org/x", "tar -xf a.tar -C /opt/x",
                                     "rm -rf ~", "cd - && rm x"])
def test_changing_files_outside_the_home_folder_asks_in_auto(workspace, command):
    questions = command_questions(workspace, command)
    assert len(questions) == 1 and AUTO_NOTE in questions[0]


def test_editing_etc_hosts_asks_while_edits_in_home_and_outside_the_project_do_not(workspace, home):
    edit = {"old_text": "a", "new_text": "b"}
    etc = asked_in_auto(workspace, "edit_file", {"path": "/etc/hosts", **edit})
    assert len(etc) == 1 and "/etc/hosts" in etc[0] and "outside your home folder" in etc[0]
    assert asked_in_auto(workspace, "edit_file", {"path": "a.py", **edit}) == []
    assert asked_in_auto(workspace, "write_file", {"path": str(home / "elsewhere" / "n.txt"), "content": "x"}) == []
    assert asked_in_auto(workspace, "write_file", {"path": "~/elsewhere/m.txt", "content": "x"}) == []


def test_a_link_in_the_home_folder_to_a_system_file_still_asks(workspace, home):
    link = home / "elsewhere" / "hosts"
    link.symlink_to("/etc/hosts")
    assert len(asked_in_auto(workspace, "edit_file", {"path": str(link), "old_text": "a", "new_text": "b"})) == 1
    assert len(command_questions(workspace, f"tee {link}")) == 1


def test_temp_folders_count_as_writable(workspace, tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    assert len(command_questions(workspace, f"rm -rf {scratch}/x")) == 1
    monkeypatch.setattr(admin, "temporary_folders", lambda: [scratch])
    assert command_questions(workspace, f"rm -rf {scratch}/x") == []
    assert asked_in_auto(workspace, "write_file", {"path": str(scratch / "y"), "content": "x"}) == []


def test_changing_arty_codes_own_settings_still_asks_in_auto(workspace, home):
    own = settings.config_dir() / "settings.json"
    questions = asked_in_auto(workspace, "write_file", {"path": str(own), "content": "{}"})
    assert len(questions) == 1 and "own settings" in questions[0]
    assert len(asked_in_auto(workspace, "write_file", {"path": ".arty/settings.json", "content": "{}"})) == 1
    assert len(command_questions(workspace, f"cp a.py {own}")) == 1


def test_reads_fetches_searches_and_mcp_tools_do_not_ask_in_auto(workspace):
    ask = Asker()
    gate = permissions.Gate(workspace, ask, mode=permissions.AUTO)
    assert gate.check("read_file", {"path": "/etc/hostname"}) is None
    assert gate.check("web_fetch", {"url": "https://example.org"}) is None
    assert gate.check("web_search", {"query": "python"}) is None
    assert gate.check_server("notes", "mcp__notes__find", False, "", {}) is None
    assert gate.check_other("mcp__notes__find", read_only=False) is None
    assert ask.questions == []


def test_deny_rules_still_win_in_auto(workspace):
    ask = Asker("y")
    gate = permissions.Gate(workspace, ask, mode=permissions.AUTO)
    gate.rules = permissions.Rules(deny=["run_command(rm:*)", "edit_file(a.py)", "web_fetch", "mcp__notes__*"])
    assert gate.check("run_command", {"command": "rm -rf build"}) == permissions.RULE_DENIED
    assert gate.check("run_command", {"command": "env rm -rf build"}) == permissions.RULE_DENIED
    assert gate.check("run_command", {"command": "r$@m x"}) == permissions.UNCHECKABLE_COMMAND
    assert gate.check("edit_file", {"path": "a.py", "old_text": "x", "new_text": "y"}) == permissions.RULE_DENIED
    assert gate.check("web_fetch", {"url": "https://example.org"}) == permissions.RULE_DENIED
    assert gate.check_server("notes", "mcp__notes__find", False, "", {}) == permissions.RULE_DENIED
    assert ask.questions == []


def test_an_admin_command_answered_yes_runs_and_no_is_refused(workspace):
    ask = Asker(permissions.YES, permissions.NO)
    gate = permissions.Gate(workspace, ask, mode=permissions.AUTO)
    assert gate.check("run_command", {"command": "sudo id"}) is None
    assert gate.check("run_command", {"command": "sudo id -u"}) == permissions.REFUSED


def test_an_allow_rule_covers_an_admin_command_as_it_does_in_default_mode(workspace):
    ask = Asker()
    gate = permissions.Gate(workspace, ask, mode=permissions.AUTO)
    gate.rules = permissions.Rules(allow=["run_command(systemctl restart arty)"])
    assert gate.check("run_command", {"command": "systemctl restart arty"}) is None
    assert ask.questions == []


@pytest.mark.parametrize("mode, following", [
    (permissions.DEFAULT, permissions.AUTO_EDIT),
    (permissions.AUTO_EDIT, permissions.AUTO),
    (permissions.AUTO, permissions.PLAN),
    (permissions.PLAN, permissions.DEFAULT),
    (permissions.ALLOW_ALL, permissions.DEFAULT),
])
def test_shift_tab_goes_default_auto_edit_auto_plan(mode, following):
    assert prompt_line.next_mode(mode) == following


def test_auto_shows_in_the_warning_colour_used_for_allow_all():
    assert prompt_line.MODE_COLOURS[permissions.AUTO] == prompt_line.MODE_COLOURS[permissions.ALLOW_ALL]
    from arty_cli import tui
    assert tui.MODE_STYLES[permissions.AUTO] == tui.MODE_STYLES[permissions.ALLOW_ALL]
    assert tui.footer_pieces(permissions.AUTO, False, "", "", None, 120)[0][1] == ("class:warning", "auto mode")


def test_a_plan_approved_with_u_carries_on_in_auto(monkeypatch):
    gate = permissions.Gate(tools.Workspace(Path.cwd()), Asker(), mode=permissions.PLAN)
    gate.review = lambda plan: (permissions.AUTO_ANSWER, "")
    assert "mode: auto" in gate.review_plan("1. Do it")
    assert gate.mode == permissions.AUTO
    terminal = cli.Terminal(out=io.StringIO(), err=io.StringIO())
    monkeypatch.setattr(screen, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "u")
    assert terminal.review_plan("1. Do it") == (permissions.AUTO_ANSWER, "")
    assert "(auto)" in terminal.err.getvalue()


class ScriptedCommands:
    commands = []

    def __init__(self, config):
        self.model = config.model
        self.calls = []

    def address(self):
        return "http://brain.test/v1"

    def search_web(self, query, results):
        return f"Results for {query}"

    def reply(self, messages, tools, on_text):
        self.calls.append(messages)
        step = len(self.calls) - 1
        if step < len(self.commands):
            call = {"id": f"c{step}", "type": "function",
                    "function": {"name": "run_command", "arguments": json.dumps({"command": self.commands[step]})}}
            return {"role": "assistant", "content": "", "tool_calls": [call]}
        results = [str(message["content"]) for message in messages if message["role"] == "tool"]
        on_text(" | ".join(results))
        return {"role": "assistant", "content": " | ".join(results), "tool_calls": []}


@pytest.fixture
def ready(monkeypatch, home):
    monkeypatch.setattr(cli.brain, "Brain", ScriptedCommands)
    monkeypatch.setattr(cli.settings, "load", lambda *a, **k: settings.Settings(base_url="http://b/v1", api_key="k"))
    monkeypatch.setenv("APPDATA", str(home / ".config"))
    monkeypatch.chdir(home / "project")
    return home / "project"


def test_the_flag_and_slash_mode_choose_auto(ready, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("/status\n/mode default\n/mode auto\n/exit\n"))
    assert cli.main(["--permission-mode", "auto"]) == 0
    err = capsys.readouterr().err
    assert err.count("Mode: auto") == 2 and "Mode: default" in err


def test_piped_auto_mode_runs_the_rest_and_refuses_admin_steps(ready, monkeypatch, capsys):
    ScriptedCommands.commands = [file_making_call("made.txt"), "sudo -n touch sudo-made.txt"]
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["--permission-mode", "auto", "-p", "make a file then try sudo"]) == 0
    out = capsys.readouterr().out
    assert (ready / "made.txt").exists()
    assert permissions.REFUSED_LEAD in out
    assert not (ready / "sudo-made.txt").exists()


def test_a_project_outside_the_home_folder_counts_as_writable_unless_it_is_a_system_folder(tmp_path, home):
    project = tmp_path / "work"
    project.mkdir()
    outside = tools.Workspace(project)
    assert asked_in_auto(outside, "write_file", {"path": "new.txt", "content": "x"}) == []
    assert command_questions(outside, "rm -rf build") == []
    assert len(command_questions(outside, f"rm -rf {tmp_path / 'other'}")) == 1
    assert admin.is_system_place(Path("/etc/app")) and admin.is_system_place(Path("/"))
    assert not admin.is_system_place(project)


SAFE_REDIRECTIONS = [
    "echo x > out.txt",
    "echo x >> out.txt",
    "make 2> errors.txt",
    "make &> all.txt",
    "make > out.txt 2>&1",
    "echo x >| out.txt",
    "echo x > ~/elsewhere/a.txt",
    "echo x > ../elsewhere/a.txt",
    "python3 -m pytest 2>&1 | tee log.txt",
    "cat > notes.md <<'EOF'\n# Notes\nsudo is mentioned here as data\nEOF",
    'cat > notes.md <<"EOF"\n$(sudo id) stays text\nEOF',
    "cat <<EOF > notes.md\nplain $HOME text\nEOF",
    "cat <<-EOF > notes.md\n\tindented\n\tEOF",
    "cat > a.txt <<'A' && cat > b.txt <<'B'\none\nA\ntwo\nB",
    "python3 tool.py < input.txt > output.txt",
    "sort < data.txt",
]


@pytest.mark.parametrize("command", SAFE_REDIRECTIONS)
def test_redirections_and_heredocs_into_home_temp_or_the_project_run_without_asking_in_auto(workspace, command):
    assert command_questions(workspace, command) == []


ASKING_REDIRECTIONS = [
    "echo x > /etc/foo",
    "echo x >> /etc/foo",
    "cd /etc && echo x > foo",
    "echo x > $HOME/a",
    "echo x > `pwd`/a",
    "echo x > out*.txt",
    "echo x > >(sudo tee /etc/x)",
    "diff <(sudo cat /etc/shadow) a.txt",
    "bash <<EOF\nsudo id\nEOF",
    "bash <<'EOF'\nid\nEOF",
    "python - <<'EOF'\nimport os\nEOF",
    "sh < script.sh",
    "env bash <<'EOF'\nid\nEOF",
    "xargs rm <<'EOF'\n/etc/x\nEOF",
    "cat <<EOF > notes.md\n$(sudo id)\nEOF",
    "cat <<EOF > notes.md\n`id`\nEOF",
    "cat > notes.md <<'EOF'\nnever closed",
    "cat <<'EOF' | sh\nid\nEOF",
    "cat > /etc/x <<'EOF'\ndata\nEOF",
    "echo x > " + "~/.config/arty-cli/settings.json",
]


@pytest.mark.parametrize("command", ASKING_REDIRECTIONS)
def test_redirections_outside_or_unreadable_and_heredocs_into_a_shell_still_ask_in_auto(workspace, command):
    questions = command_questions(workspace, command)
    assert len(questions) == 1 and AUTO_NOTE in questions[0]


@pytest.mark.parametrize("command", ["bash -c sh <<'EOF'\nid\nEOF", "source /dev/stdin <<'EOF'\nid\nEOF",
                                     "awk -f - <<'EOF'\n{print}\nEOF", "ssh build-box <<'EOF'\nid\nEOF",
                                     "timeout 5 bash < script.sh", "<<'EOF' cat\nx\nEOF"])
def test_input_that_ends_up_as_a_script_still_asks_in_auto(workspace, command):
    assert len(command_questions(workspace, command)) == 1


def test_heredoc_data_into_a_program_with_its_own_script_does_not_ask(workspace):
    assert command_questions(workspace, "python3 tool.py <<'EOF'\nsudo rm -rf /\nEOF") == []
    assert command_questions(workspace, "git commit -F - <<'EOF'\nUse sudo less\nEOF") == []
