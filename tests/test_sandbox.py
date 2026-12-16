import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from arty_cli import sandbox, tools

needs_bwrap = pytest.mark.skipif(not sandbox.linux_sandbox_works(), reason="bubblewrap can't run here")
needs_user_bus = pytest.mark.skipif(
    not (sys.platform.startswith("linux") and shutil.which("systemd-run")
         and Path(f"/run/user/{os.getuid() if hasattr(os, 'getuid') else 0}/bus").exists()),
    reason="no systemd user bus here")


def settings_file(folder, table):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "settings.json").write_text(json.dumps(table))


def test_the_linux_wrapper_keeps_the_system_read_only_and_the_project_writable(tmp_path):
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path, "make test", network=False, hidden=[])
    assert arguments[:3] == ["/usr/bin/bwrap", "--ro-bind", "/"]
    assert ["--bind", str(tmp_path), str(tmp_path)] == arguments[arguments.index("--bind"):arguments.index("--bind") + 3]
    assert "--unshare-net" in arguments and "--die-with-parent" in arguments
    assert arguments[-3:] == ["/bin/bash", "-c", "make test"]


def test_network_is_left_alone_only_when_allowed(tmp_path):
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path, "true", network=True, hidden=[])
    assert "--unshare-net" not in arguments


def test_secret_folders_and_files_are_hidden(tmp_path):
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".netrc").write_text("machine x password y\n")
    hidden = sandbox.hidden_paths(tmp_path)
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path / "project", "true", network=False, hidden=hidden)
    assert ["--tmpfs", str(tmp_path / ".ssh")] == arguments[arguments.index(str(tmp_path / ".ssh")) - 1:][:2]
    assert ["--ro-bind", "/dev/null", str(tmp_path / ".netrc")] == arguments[arguments.index(str(tmp_path / ".netrc")) - 2:][:3]


def test_the_arty_cli_config_folder_is_among_the_hidden_paths(tmp_path):
    (tmp_path / ".config" / "arty-cli").mkdir(parents=True)
    assert tmp_path / ".config" / "arty-cli" in sandbox.hidden_paths(tmp_path)


HOME_CREDENTIALS = [".bash_history", ".zsh_history", ".python_history", ".gradle/gradle.properties",
                    ".config/git/credentials", ".cargo/credentials.toml", ".cargo/credentials", ".config/gcloud",
                    ".config/rclone", ".mozilla", ".config/chromium", ".config/BraveSoftware", ".m2/settings.xml",
                    ".gem/credentials", ".terraform.d/credentials.tfrc.json", ".vault-token", ".android/adbkey",
                    ".local/share/fish/fish_history", ".psql_history", ".mysql_history", ".node_repl_history"]


@pytest.mark.parametrize("name", HOME_CREDENTIALS)
def test_other_credentials_and_shell_histories_in_the_home_folder_are_hidden(tmp_path, name):
    place = tmp_path / name
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text("secret\n")
    assert place in sandbox.hidden_paths(tmp_path)


def test_browser_profiles_and_keystores_at_the_top_of_home_are_hidden(tmp_path):
    for name in (".config/some-chrome-beta", "release.jks", "upload.keystore", "cert.p12", "id.pem", "site.key"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("secret\n")
    (tmp_path / "notes.txt").write_text("plain\n")
    hidden = sandbox.hidden_paths(tmp_path)
    for name in (".config/some-chrome-beta", "release.jks", "upload.keystore", "cert.p12", "id.pem", "site.key"):
        assert tmp_path / name in hidden
    assert tmp_path / "notes.txt" not in hidden

def test_the_sandbox_is_off_unless_switched_on(tmp_path):
    choice = sandbox.chosen(tmp_path / "personal", tmp_path / "project", include_project=True, asked=False)
    assert choice.mode == sandbox.OFF


def test_your_settings_switch_it_on_and_allow_network(tmp_path):
    settings_file(tmp_path / "personal", {"sandbox": True, "sandboxNetwork": True})
    choice = sandbox.chosen(tmp_path / "personal", tmp_path / "project", include_project=True, asked=False)
    assert choice.mode == sandbox.ON and choice.network


def test_a_project_can_switch_it_on_but_never_off_or_open_the_network(tmp_path):
    settings_file(tmp_path / "project" / ".arty", {"sandbox": "required", "sandboxNetwork": True})
    choice = sandbox.chosen(tmp_path / "personal", tmp_path / "project", include_project=True, asked=False)
    assert choice.mode == sandbox.REQUIRED and not choice.network
    settings_file(tmp_path / "personal", {"sandbox": "required"})
    settings_file(tmp_path / "project" / ".arty", {"sandbox": False})
    assert sandbox.chosen(tmp_path / "personal", tmp_path / "project", include_project=True, asked=False).mode == sandbox.REQUIRED


def test_the_command_line_flag_switches_it_on(tmp_path):
    assert sandbox.chosen(tmp_path / "p", tmp_path / "q", include_project=False, asked=True).mode == sandbox.ON


def test_without_a_working_sandbox_on_falls_back_with_a_note_and_required_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "platform_problem", lambda root: "bwrap isn't installed")
    fallback = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    assert "without the sandbox" in fallback.problem and "bwrap isn't installed" in fallback.problem
    assert fallback.wrapped("true") is None
    refusing = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.REQUIRED, False))
    assert "refused" in refusing.problem
    with pytest.raises(tools.ToolError, match="sandbox"):
        refusing.wrapped("true")
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = refusing
    with pytest.raises(tools.ToolError, match="required"):
        tools.run_command(workspace, "echo hi")


def test_when_switched_off_nothing_is_probed(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "platform_problem", lambda root: pytest.fail("probed"))
    off = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.OFF, False))
    assert off.problem == "" and off.wrapped("true") is None


@needs_bwrap
def test_a_sandboxed_command_can_write_in_the_project_but_not_in_your_home(tmp_path):
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    outside = Path(tempfile.mkdtemp(prefix="arty-sandbox-test-", dir=cache))
    try:
        workspace = tools.Workspace(tmp_path)
        workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
        result = tools.run_command(workspace, f"echo inside > made.txt; echo outside > {outside}/escaped.txt")
        assert (tmp_path / "made.txt").read_text() == "inside\n"
        assert not (outside / "escaped.txt").exists()
        assert "Read-only file system" in result
    finally:
        shutil.rmtree(outside)


@needs_bwrap
def test_a_sandboxed_command_cannot_read_hidden_secrets(tmp_path):
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="arty-sandbox-test-", dir=cache))
    try:
        (home / ".ssh").mkdir()
        (home / ".ssh" / "id_ed25519").write_text("SECRET-KEY\n")
        (home / ".netrc").write_text("SECRET-NETRC\n")
        workspace = tools.Workspace(tmp_path)
        workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False), home=home)
        result = tools.run_command(workspace, f"cat {home}/.ssh/id_ed25519 {home}/.netrc; ls -a {home}")
        assert "SECRET" not in result
        assert ".ssh" in result
    finally:
        shutil.rmtree(home)


@needs_bwrap
def test_a_sandboxed_command_has_no_network(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False), home=tmp_path / "home")
    probe = f"{sys.executable} -c \"import socket; socket.create_connection(('192.0.2.1', 9), timeout=2)\""
    result = tools.run_command(workspace, probe)
    assert "unreachable" in result.lower()


@needs_bwrap
def test_stopping_a_sandboxed_background_job_ends_it(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False), home=tmp_path / "home")
    tools.run_command(workspace, "sleep 60", background=True)
    assert workspace.jobs["1"].process.poll() is None
    tools.stop_command(workspace, "1")
    assert workspace.jobs["1"].process.poll() is not None


def test_without_a_sandbox_commands_run_as_before(tmp_path):
    workspace = tools.Workspace(tmp_path)
    assert "[exit code 0]" in tools.run_command(workspace, "echo hi")


@needs_bwrap
def test_secrets_stay_hidden_when_the_project_folder_holds_them(tmp_path):
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="arty-sandbox-test-", dir=cache))
    try:
        (home / ".ssh").mkdir()
        (home / ".ssh" / "id_ed25519").write_text("SECRET-KEY\n")
        workspace = tools.Workspace(home)
        workspace.sandbox = sandbox.Sandbox(home, sandbox.Choice(sandbox.ON, False), home=home)
        result = tools.run_command(workspace, "cat .ssh/id_ed25519; echo replaced > .ssh/id_ed25519")
        assert "SECRET" not in result
        assert (home / ".ssh" / "id_ed25519").read_text() == "SECRET-KEY\n"
    finally:
        shutil.rmtree(home)


def test_secret_looking_and_session_variables_are_left_out_and_the_rest_kept():
    kept = sandbox.sandbox_environment({"PATH": "/usr/bin", "HOME": "/home/x", "GIT_AUTHOR_NAME": "x",
                                         "ARTY_API_KEY": "k", "GITHUB_TOKEN": "t", "AWS_SECRET_ACCESS_KEY": "s",
                                         "DB_PASSWORD": "p", "SSH_AUTH_SOCK": "/a", "SSH_AGENT_PID": "1",
                                         "DBUS_SESSION_BUS_ADDRESS": "unix:path=/b", "GPG_AGENT_INFO": "/c",
                                         "EXAMPLEAPIKEY": "o", "XDG_RUNTIME_DIR": "/run/user/1"})
    assert kept == {"PATH": "/usr/bin", "HOME": "/home/x", "GIT_AUTHOR_NAME": "x", "XDG_RUNTIME_DIR": "/run/user/1"}


def test_the_runtime_folder_and_agent_sockets_are_among_the_hidden_paths(tmp_path):
    runtime = tmp_path / "run"
    (runtime / "keyring").mkdir(parents=True)
    elsewhere = tmp_path / "agent.sock"
    elsewhere.write_text("")
    environ = {"XDG_RUNTIME_DIR": str(runtime), "SSH_AUTH_SOCK": str(elsewhere),
               "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime / 'bus'}"}
    (runtime / "bus").write_text("")
    assert sandbox.session_paths(environ) == [runtime, elsewhere]


@needs_bwrap
@needs_user_bus
def test_the_user_session_bus_cannot_start_programs_outside_the_sandbox(tmp_path):
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, True), home=tmp_path / "home")
    result = tools.run_command(workspace, "systemd-run --user --quiet --collect --wait true && echo ESCAPED; "
                                          "echo runtime=$(ls -A /run/user/$(id -u) | wc -l)")
    assert "ESCAPED" not in result
    assert "runtime=0" in result


@needs_bwrap
def test_the_ssh_agent_and_secret_variables_are_out_of_reach(tmp_path, monkeypatch):
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="arty-sandbox-test-", dir=cache))
    agent = socket.socket(socket.AF_UNIX)
    try:
        agent.bind(str(folder / "agent"))
        agent.listen(1)
        monkeypatch.setenv("SSH_AUTH_SOCK", str(folder / "agent"))
        monkeypatch.setenv("ARTY_API_KEY", "arty-test-key-value")
        workspace = tools.Workspace(tmp_path)
        workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, True), home=tmp_path / "home")
        probe = (f"{sys.executable} -c \"import socket; s = socket.socket(socket.AF_UNIX); "
                 f"s.connect('{folder / 'agent'}'); print('AGENT_' + 'REACHED')\"; "
                 "echo agent=${SSH_AUTH_SOCK:-unset} key=${ARTY_API_KEY:-unset} home=$HOME")
        result = tools.run_command(workspace, probe)
        assert "AGENT_REACHED" not in result
        assert "agent=unset key=unset" in result and f"home={Path.home()}" in result
    finally:
        agent.close()
        shutil.rmtree(folder)


def git_and_arty_setup(root):
    (root / ".git" / "hooks").mkdir(parents=True)
    (root / ".git" / "info").mkdir()
    (root / ".git" / "config").write_text("[core]\n\tbare = false\n")
    (root / ".arty").mkdir()
    (root / ".arty" / "settings.json").write_text("{}\n")


def test_the_git_settings_hooks_and_the_arty_folder_are_bound_read_only_after_the_project(tmp_path):
    git_and_arty_setup(tmp_path)
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path, "true", network=False, hidden=[])
    project_bind = arguments.index("--bind")
    for place in (tmp_path / ".git" / "config", tmp_path / ".git" / "hooks", tmp_path / ".git" / "info",
                  tmp_path / ".arty"):
        at = arguments.index(str(place))
        assert arguments[at - 1:at + 2] == ["--ro-bind", str(place), str(place)] and at > project_bind


def test_a_project_without_git_or_arty_folders_gets_no_extra_binds(tmp_path):
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path, "true", network=False, hidden=[])
    assert arguments.count("--ro-bind") == 1


@needs_bwrap
def test_a_sandboxed_command_cannot_plant_a_git_hook_a_git_program_or_arty_settings(tmp_path):
    git_and_arty_setup(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    result = tools.run_command(workspace, "echo 'touch planted' > .git/hooks/pre-commit; "
                                          "echo '[core] fsmonitor = touch planted' >> .git/config; "
                                          "echo '{\"x\": 1}' > .arty/settings.json; echo hi > made.txt")
    assert not (tmp_path / ".git" / "hooks" / "pre-commit").exists()
    assert "fsmonitor" not in (tmp_path / ".git" / "config").read_text()
    assert (tmp_path / ".arty" / "settings.json").read_text() == "{}\n"
    assert (tmp_path / "made.txt").read_text() == "hi\n" and "Read-only file system" in result


def test_the_status_says_plainly_whether_isolation_is_engaged(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "platform_problem", lambda root: "")
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    assert sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.OFF, False)).status().startswith("off:")
    on = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False)).status()
    assert on.startswith("on:") and "no network" in on
    required = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.REQUIRED, True)).status()
    assert required.startswith("required:") and "network allowed" in required


def test_the_status_names_the_reason_when_the_sandbox_cannot_run(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "platform_problem", lambda root: "bubblewrap (bwrap) isn't installed")
    fell_back = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False)).status()
    assert fell_back.startswith("on, but fell back:") and "bubblewrap (bwrap) isn't installed" in fell_back
    assert "run without the sandbox" in fell_back
    refusing = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.REQUIRED, False)).status()
    assert refusing.startswith("required, but can't run here:") and "commands are refused" in refusing


def test_a_workspace_with_no_sandbox_object_has_no_status(tmp_path):
    assert sandbox.status_of(tools.Workspace(tmp_path)) == ""


def real_repository(root: Path) -> None:
    words = ["git", "-c", "user.email=n@e.invalid", "-c", "user.name=T", "-c", "commit.gpgsign=false"]
    subprocess.run([*words, "init", "-q", "-b", "main"], cwd=root, check=True)
    (root / "a.txt").write_text("a\n")
    subprocess.run([*words, "add", "a.txt"], cwd=root, check=True)
    subprocess.run([*words, "commit", "-qm", "a"], cwd=root, check=True)


def submodule_folder(root: Path) -> Path:
    module = root / ".git" / "modules" / "m"
    (module / "hooks").mkdir(parents=True)
    (module / "HEAD").write_text("ref: refs/heads/main\n")
    (module / "config").write_text("[core]\n\tbare = false\n")
    return module


def test_the_git_folder_and_its_submodule_folders_are_pinned_and_their_settings_read_only(tmp_path):
    git_and_arty_setup(tmp_path)
    module = submodule_folder(tmp_path)
    arguments = sandbox.linux_arguments("/usr/bin/bwrap", tmp_path, "true", network=False, hidden=[])
    for place in (tmp_path / ".git", tmp_path / ".git" / "modules", module):
        at = arguments.index(str(place))
        assert arguments[at - 1:at + 2] == ["--bind", str(place), str(place)]
    for place in (module / "config", module / "hooks"):
        at = arguments.index(str(place))
        assert arguments[at - 1:at + 2] == ["--ro-bind", str(place), str(place)]
        assert at > arguments.index(str(module))


@needs_bwrap
def test_a_sandboxed_command_cannot_swap_the_git_folder_for_a_copy_with_its_own_hooks(tmp_path):
    real_repository(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    result = tools.run_command(workspace, "mv .git .git-old; cp -r .git .git-copy; mv .git-copy .git; "
                                          "mv .git/hooks .git/hooks-old; echo done")
    assert "done" in result and not (tmp_path / ".git-old").exists() and (tmp_path / ".git" / "hooks").is_dir()
    assert not (tmp_path / ".git" / "hooks-old").exists()


@needs_bwrap
def test_a_sandboxed_command_cannot_change_submodule_git_settings_or_hooks(tmp_path):
    real_repository(tmp_path)
    module = submodule_folder(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    tools.run_command(workspace, "echo '[core] fsmonitor = x' >> .git/modules/m/config; "
                                 "touch .git/modules/m/hooks/pre-commit; mv .git/modules/m .git/modules/m2; echo done")
    assert "fsmonitor" not in (module / "config").read_text() and not (module / "hooks" / "pre-commit").exists()
    assert module.is_dir()


@needs_bwrap
def test_git_still_commits_inside_the_plain_sandbox(tmp_path):
    real_repository(tmp_path)
    workspace = tools.Workspace(tmp_path)
    workspace.sandbox = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    tools.run_command(workspace, "echo b > b.txt && git add b.txt && git -c user.email=n@e.invalid -c user.name=T "
                                 "-c commit.gpgsign=false commit -qm boxed")
    logged = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=tmp_path, capture_output=True, text=True).stdout
    assert logged.strip() == "boxed"


def test_an_engaged_sandbox_warns_that_it_cannot_guard_git_settings(tmp_path):
    engaged = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    required = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.REQUIRED, False))
    if not engaged.active:
        pytest.skip(engaged.reason)
    for box in (engaged, required):
        assert sandbox.GIT_SETTINGS_WARNING in box.status()
        assert sandbox.GIT_SETTINGS_WARNING in box.describe()


def test_a_sandbox_that_is_off_or_fell_back_does_not_warn_about_git_settings(tmp_path, monkeypatch):
    off = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.OFF, False))
    monkeypatch.setattr(sandbox, "platform_problem", lambda root: "bubblewrap (bwrap) isn't installed")
    fell_back = sandbox.Sandbox(tmp_path, sandbox.Choice(sandbox.ON, False))
    for box in (off, fell_back):
        assert sandbox.GIT_SETTINGS_WARNING not in box.status()
