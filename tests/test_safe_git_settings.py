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
    neutral = dict(safe_git.overrides([("local", name, "./run") for name in named], {}))
    assert set(named) <= set(neutral)
    assert neutral["core.hooksPath"] == os.devnull and neutral["protocol.ext.allow"] == "never"
    assert neutral["credential.https://example.com.helper"] == "" and neutral["filter.x.required"] == "false"


def test_ordinary_settings_are_left_alone():
    planted = [("local", name, "x") for name in ("user.name", "user.email", "core.autocrlf", "remote.origin.url")]
    assert safe_git.overrides(planted, {}) == safe_git.overrides([], {})


def test_settings_travel_in_the_environment_not_the_command_line():
    shown = safe_git.settings_environment([("filter.a=b.clean", ""), ("core.fsmonitor", "false")])
    assert shown == {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "filter.a=b.clean",
                     "GIT_CONFIG_KEY_1": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "", "GIT_CONFIG_VALUE_1": "false"}


def test_inherited_git_variables_are_dropped_but_identity_is_kept():
    kept = safe_git.environment({"PATH": "/usr/bin", "GIT_DIR": "/elsewhere", "GIT_EXTERNAL_DIFF": "x",
                                 "GIT_CONFIG": "/x", "GIT_AUTHOR_NAME": "sam", "GIT_COMMITTER_EMAIL": "s@x"})
    assert kept["PATH"] == "/usr/bin" and kept["GIT_AUTHOR_NAME"] == "sam" and kept["GIT_COMMITTER_EMAIL"] == "s@x"
    assert not {"GIT_DIR", "GIT_EXTERNAL_DIFF", "GIT_CONFIG"} & set(kept)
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
    planted = [("local", "user.name", "x"), ("local", "remote.near.uploadpack", "./x")]
    assert safe_git.unswitchable_setting(planted) == "remote.near.uploadpack"
    assert safe_git.unswitchable_setting([("local", "remote.near.url", "x")]) == ""


def test_a_partial_clone_is_told_not_to_fetch_lazily():
    assert safe_git.is_partial_clone([("local", "extensions.partialclone", "origin")])
    assert safe_git.is_partial_clone([("local", "remote.origin.promisor", "true")])
    assert not safe_git.is_partial_clone([("local", "remote.origin.url", "x")])


def test_listed_settings_keep_their_scope_and_value():
    listed = ("global\0file:/home/u/.gitconfig\0core.sshcommand\nssh -i k\0local\0file:.git/config\0"
              "Filter.Up.CLEAN\n./x\0local\0file:.git/config\0core.bare\0global\0file:/w/p\0core.pager\nx\0")
    entries = safe_git.setting_entries(listed, lambda origin: origin == "file:/w/p")
    assert entries == [("planted", "core.sshcommand", "ssh -i k"), ("local", "filter.Up.clean", "./x"),
                       ("local", "core.bare", "true"), ("planted", "core.pager", "x")]
    assert safe_git.setting_entries(listed)[0] == ("global", "core.sshcommand", "ssh -i k")
