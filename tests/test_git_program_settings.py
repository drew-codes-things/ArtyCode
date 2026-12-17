import pytest

from arty_cli import admin, permissions

DRIFTED_OR_INDIRECT = [
    "man.x.cmd", "man.viewer", "sendemail.tocmd", "guitool.a.cmd", "browser.a.path", "difftool.a.path",
    "gc.recentObjectsHook", "remote.o.vcs", "hook.a.command", "help.browser", "web.browser", "instaweb.httpd",
    "sendemail.smtpServer", "Man.Viewer", "MAN.Zz.CMD", "man.Some.Tool.path", "sendemail.work.tocmd",
]
STILL_ASKED = ["core.hooksPath", "alias.x", "filter.a.clean", "include.path", "includeIf.gitdir:x.path",
               "gpg.ssh.program", "protocol.ext.allow", "protocol.allow", "remote.o.uploadpack", "core.gitProxy",
               "credential.https://x.helper", "submodule.s.update", "pager.log"]


@pytest.mark.parametrize("name", DRIFTED_OR_INDIRECT + STILL_ASKED)
def test_setting_a_program_git_would_pick_is_asked_about(name):
    assert admin.git_reason("git", ["config", name, "v"])


@pytest.mark.parametrize("words", [
    ["config", "--file", ".git/config", "man.viewer", "zz"], ["config", "-f", "x", "man.zz.cmd", "v"],
    ["-C", "sub", "config", "--add", "man.zz.cmd", "x"], ["config", "--replace-all", "help.browser", "x"],
    ["config", "set", "web.browser", "x"], ["-c", "a.b=c", "config", "--local", "man.viewer", "zz"],
    ["config", "--add", "instaweb.httpd"],
])
def test_every_way_of_writing_such_a_setting_is_asked_about(words):
    assert admin.git_reason("git", words)


@pytest.mark.parametrize("words", [["config", "man.viewer"], ["config", "--get", "man.zz.cmd"],
                                   ["config", "user.name", "x"], ["config", "branch.main.remote", "origin"],
                                   ["config", "--unset", "web.browser"]])
def test_reading_and_ordinary_settings_stay_quiet(words):
    assert admin.git_reason("git", words) == ""


@pytest.mark.parametrize("name", ["man.viewer", "help.browser", "web.browser", "instaweb.httpd",
                                  "sendemail.smtpserver", "man.zz.cmd", "remote.o.vcs"])
def test_a_local_setting_that_picks_a_program_counts_in_another_place(name):
    assert permissions.local_setting_names_a_program(f"local\t{name}=zz")
