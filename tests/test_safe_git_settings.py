import os

from arty_cli import safe_git


def test_every_setting_that_names_a_program_gets_a_harmless_value():
    named = ["core.fsmonitor", "core.sshcommand", "core.askpass", "core.alternaterefscommand",
             "core.pager", "core.editor", "sequence.editor", "pager.log", "diff.external", "diff.x.textconv",
             "diff.x.command", "filter.x.clean", "filter.x.smudge", "filter.x.process", "filter.x.required",
             "merge.x.driver", "difftool.x.cmd", "mergetool.x.path", "credential.helper",
             "credential.https://example.com.helper", "uploadpack.packobjectshook", "gpg.program",
             "gpg.openpgp.program", "gpg.x509.program", "gpg.ssh.program", "gpg.ssh.defaultkeycommand",
             "log.showsignature", "merge.verifysignatures",
             "commit.gpgsign", "tag.gpgsign", "push.gpgsign", "interactive.difffilter", "submodule.m.update",
             "trailer.x.command", "trailer.x.cmd", "tar.tgz.command", "sendemail.sendmailcmd", "imap.tunnel",
             "browser.x.cmd", "filter.a=b.clean"]
    neutral = safe_git.neutral_settings(named)
    assert set(named) <= set(neutral)
    assert neutral["core.hooksPath"] == os.devnull and neutral["protocol.ext.allow"] == "never"
    assert neutral["credential.https://example.com.helper"] == "" and neutral["filter.x.required"] == "false"


def test_ordinary_settings_are_left_alone():
    neutral = safe_git.neutral_settings(["user.name", "user.email", "core.autocrlf", "remote.origin.url"])
    assert neutral == safe_git.ALWAYS_SET


def test_settings_travel_in_the_environment_not_the_command_line():
    shown = safe_git.settings_environment({"filter.a=b.clean": "", "core.fsmonitor": "false"})
    assert shown == {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "filter.a=b.clean",
                     "GIT_CONFIG_KEY_1": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "", "GIT_CONFIG_VALUE_1": "false"}


def test_inherited_git_variables_are_dropped_but_identity_is_kept():
    kept = safe_git.environment({"PATH": "/usr/bin", "GIT_DIR": "/elsewhere", "GIT_SSH_COMMAND": "x",
                                 "GIT_CONFIG_GLOBAL": "/x", "GIT_AUTHOR_NAME": "sam", "GIT_COMMITTER_EMAIL": "s@x"})
    assert kept["PATH"] == "/usr/bin" and kept["GIT_AUTHOR_NAME"] == "sam" and kept["GIT_COMMITTER_EMAIL"] == "s@x"
    assert not {"GIT_DIR", "GIT_SSH_COMMAND", "GIT_CONFIG_GLOBAL"} & set(kept)
    assert kept["GIT_PAGER"] == "cat" and kept["GIT_EDITOR"] == ":" and kept["GIT_TERMINAL_PROMPT"] == "0"


def test_diff_showing_commands_never_use_outside_diff_programs():
    assert safe_git.without_programs(("show", "HEAD")) == ["show", "--no-ext-diff", "--no-textconv",
                                                           "--ignore-submodules=all", "HEAD"]
    assert safe_git.without_programs(("status", "-s")) == ["status", "--ignore-submodules=all", "-s"]
    assert safe_git.without_programs(("fetch", "o")) == ["fetch", "--no-recurse-submodules", "o"]
    assert safe_git.without_programs(("blame", "a.txt")) == ["blame", "--no-textconv", "a.txt"]
    assert safe_git.without_programs(("rev-parse", "HEAD")) == ["rev-parse", "HEAD"]
    assert safe_git.without_programs(()) == []


def test_any_command_is_refused_when_a_first_value_wins_setting_names_a_program():
    assert safe_git.unswitchable_setting(["user.name", "remote.near.uploadpack"]) == "remote.near.uploadpack"
    assert safe_git.unswitchable_setting(["core.gitProxy"]) == "core.gitProxy"
    assert safe_git.unswitchable_setting(["remote.near.url"]) == ""


def test_a_partial_clone_is_told_not_to_fetch_lazily():
    assert safe_git.is_partial_clone(["extensions.partialclone"])
    assert safe_git.is_partial_clone(["remote.origin.promisor"])
    assert not safe_git.is_partial_clone(["remote.origin.url"])
