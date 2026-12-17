# Built-in working rules

[Back to the README](../README.md)

Out of the box Arty works by a short set of engineering rules, added to what the model is told (about 1,600
characters):

- read the code and its callers first, match the project's patterns, make the smallest change, never make things up;
- no comments or docstrings in code it writes (shebangs, encoding lines, lint or type suppressions and license headers
  are fine), and never the em dash character;
- ask before anything destructive, otherwise decide, note the assumption and carry on;
- nothing is done until a test, build, lint or run shows it, or the report says `UNVERIFIED`;
- end a task that changes files with a report: Outcome, Changed, Verification, Assumptions and Open items.

ArtyCode keeps the record itself, so the model spends no steps on it: when the rules are on or tell-only, each request
that changed files gets an entry at the end of `.arty/history.md`, written by ArtyCode from what it already holds: the
date and the request, Status (the report's Outcome; otherwise DONE if a command ran after the last change and
UNVERIFIED if not; PARTIAL for a request stopped part way), the files changed, What (the report's Changed), Why (its
Assumptions), Verified by (each command run, with what it showed), Not verified and Left open (its Open items).
When `.arty/history.md` or the `.arty` folder is a link (a project could ship one pointing at a file of yours),
ArtyCode says so and writes nothing; the same goes for saving a rule to `.arty/settings.json` and for screenshots.

They are also checked, not only told:

- After every `write_file`, `edit_file`, `multi_edit` or `notebook_edit`, the lines that request added are checked for
  comments (Python, shell and other `#` languages, and the `//` and `/* */` family: JavaScript, TypeScript, Go, Rust,
  C, Java, Kotlin, Swift, C#, CSS and more) and for em dashes (in any file). The tool result names each line to fix.
- When the model says it has finished a request that changed files, it is sent back if comments or em dashes it added
  are still there (up to three times), once if nothing was run to check the work after the last change (a test,
  build, lint or the program; looking around with `ls`, `cat` or `git` doesn't count) and the report doesn't say
  `UNVERIFIED` (a command that wasn't found, or a test run that failed, doesn't count; with the finish check off, a
  failing last test run is named in that send-back). Every send-back ends with the report shape.
- The done contract: a request that changed files can't end as done while a check it ran is failing or has not run
  since the last change. The checks are the tests, builds and lints the model ran in the request, plus the ones it ran
  in earlier requests of the same chat (an edit means they must run again). A test is told by the same test-command
  rules as the finish check; builds and lints come from a short list of known commands (`ruff`, `flake8`, `pylint`,
  `mypy`, `pyright`, `eslint`, `shellcheck` and similar, `tsc`, `cargo build`, `cargo check`, `cargo clippy`,
  `go build`, `go vet`, `make`, `npm run build` and `npm run lint`, `gradle build`, `dotnet build`, `python -m
  build`), since a project has no list of its own. The model is sent back up to twice (the finish check's follow-up
  limit) with the failing and unrun commands named. If it still isn't green, the final message starts with `Not done:`
  and names each check that is failing or unrun, and the model's own text follows. A report whose Outcome is PARTIAL,
  BLOCKED or `UNVERIFIED` is left as written. Plan mode, helpers, a request that changed nothing and the rules being
  tell-only or off are untouched. ArtyCode only tells the model; any command still goes through the usual permission
  mode and the sandbox.
  A check is the command and the folder it ran in (`cwd`), so the same command in two folders is two checks, and the
  folder is shown in the `Not done:` line. Runs of the same tool in the same folder collapse to the latest one (twelve
  `pytest -k` runs are one check), except that a failing run is only replaced by a run of the same command, so a
  failing full run stays failing after a narrower pass, an edit or the next request (it shows as unrun until the same
  command passes in the same folder; a leading `cd <folder> &&` counts as the folder); at most twelve checks are kept,
  the oldest passing ones evicted first, and a failing check evicted anyway keeps the run red until it passes again;
  the `Not done:` line names four and then "and N more". A command that could not run (exit code 126 or 127) is
  reported once as `could not run` and does not use up send-backs; `--version`, `--help` and `make -n` runs are not
  checks; a check the finish check or the first send-back already followed up (same command, same folder) is not sent
  back a second time; a background job counts at the step it started, once. Files changed by a command rather than
  by an edit tool count as a change. In a git project the files listed by `git ls-files` (tracked first, then untracked
  ones not ignored, `.arty` left out, the first 50,000) are compared by size and time before and after each command,
  so a branch switch, a pull, a reset, `.github` edits and an edit with a commit in one command all count, while
  committing what was already there does not. A command that is itself a check (a test, build or lint) counts only
  when it changes tracked files, so `.coverage` or `lib/out.js` written by a check do not, and `ruff --fix` does.
  A check that rewrites a tracked file with the same content it already had (a committed bundle or badge) is not a
  change: for check commands the content of each file whose size or time changed is compared by `git hash-object`
  (line-ending settings applied) with what it was before. Files git is told not to watch (assume-unchanged,
  skip-worktree, `core.ignoreStat`), symlinks, and anything git can't hash in time count as changed when their size
  or time changed. These git runs never start a program the project names (see
  [Git that ArtyCode runs itself](usage.md#git-that-artycode-runs-itself)), and a submodule's own files are never
  looked inside. A symlink to a folder is measured by the folder itself, so a file edited in place inside a linked
  folder outside the project is not seen. Outside git, check commands never count, and other commands
  compare sizes and times of the first 5,000 files outside folders that start with a dot, `node_modules`,
  `__pycache__`, `venv`, `target`, `dist` and `build`, so a same-size write with the old time, or a change past 5,000
  files, is missed there. The known checks are
  forgotten by `/clear` and `/resume`, and `/rewind` takes them back to what was known before that request.
- Putting a request's edits back: every file the model changes with its file tools keeps its content from before, so
  one request's edits can be undone exactly. When a request ends with a check that passed before it now failing, and
  its report does not say PARTIAL, BLOCKED or UNVERIFIED, ArtyCode runs that check once more, exactly as it was run
  (the same command, folder and time limit, through the same mode, sandbox and hooks as any command), but only when
  every part of the command is itself a check. A shell wrapper (`sh -c`, `bash -e -c`, `cmd /c`,
  `powershell -Command` and the like, also behind `env`, `timeout` or another launcher), a command substitution or
  a process substitution is never re-run, and neither is a compound command that does anything else. A re-run that
  is stopped by the time limit or can't start counts as not confirmed and the edits are kept. Only if it still
  fails does it put back that request's edits to files, and only the ones still exactly as Arty left them: a file
  you (or a command)
  changed since is left alone and named. Auto mode does it on its own and says so in one line, but puts back all or
  nothing: if any file would be left alone it puts nothing back and says why (`/undo turn` then does the rest by
  hand). The default, auto-edit and allow-all modes ask once (answer no and everything stays); plan mode changes
  nothing. A check that was already failing, or had not run before the request, is never a reason, and neither is a
  check that passes on the re-run. A request that asked for a failing test first is not told apart from other
  requests; the report check and the re-run are what guard it. What cannot be put back is named: files a command
  changed or you changed (listed from the same git or size-and-time snapshot the contract uses, taken when the
  request starts), deletions or other changes made by a command, files that are not text, and anything beyond the
  last 100 kept changes. `/redo` brings put-back files back one at a time; `/undo turn back` brings back everything
  from the latest put-back at once (skipping and naming any file changed since, and any file outside the project or in `.git` or `.arty`), even after later edits, `/rewind`
  or `/resume`, and the put-back copies are saved with the conversation (private to you, the newest ten put-backs
  within about a million characters) so it also works after a restart. After a put-back the check counts as not run again, so a later request that breaks it is still caught. Set `auto_revert` to `off` (or
  `ARTY_CLI_AUTO_REVERT=off`) to turn this off; `/undo turn` still works by hand. One-shot runs (`-p`, with any
  `--output-format`) never put anything back.
- Stuck edits: when edits to one file (counted by its resolved path, so `app.py` and `./app.py` are one file) have
  failed three times in a request, ArtyCode adds one program notice, marked as coming from ArtyCode and not from you.
  If the file fits in one read (at most 250 lines and within the result size), the notice tells the model to read it
  and rewrite the whole of it with `write_file` and `overwrite: true`; for a longer file it tells the model to read
  the exact region again and replace the whole function or block with one `edit_file` copied from that fresh read.
  It is said once per file per request, and never for the `.arty` and `.git` folders.

If the model writes `.arty/scratchpad.md` or `.arty/history.md` anyway, that is allowed without asking, and
`.arty/history.md` only at its end: a change that alters an earlier entry is refused. Everything else under `.arty` is
still asked about every time, and plan mode still changes nothing. The history is meant to be kept in git.

A project's `ARTY.md` or `AGENTS.md` comes after the rules and wins where they differ. To change them:

| Where | Setting |
|---|---|
| `settings.json` in the config folder (or a trusted project's `.arty/settings.json`) | `"builtInRules": true` (the default), `"tell-only"` (told, not checked; the history is still kept) or `false` (not told, no history) |
| One run | `arty --rules on`, `--rules tell-only` or `--rules off` |
| This session | `/rules on`, `/rules tell-only`, `/rules off`; `/rules` alone shows the state |

A project's settings can turn the rules down but not back on; the command line wins for that run. The welcome lines
show the state.
