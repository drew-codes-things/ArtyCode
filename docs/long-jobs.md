# Long jobs

[Back to the README](../README.md)

A request carries on for as many steps as it needs: there is no cap on steps, rounds or time, so "make me a
calculator" or "make me a yt-dlp download web application" runs until the job is done, checked and summed up (what was
built, how it was checked and the command to run it). The model is told to keep a checklist for jobs with several
steps and to work through it without asking whether to carry on. If it stops early anyway, it is sent back once each
time: when it only says what it will do next or that it hasn't done something yet (tested it, say), when it asks "shall I continue?", when its checklist still has unfinished
items, and (up to three times) when its reply was cut off at the brain's reply length limit, with a note to write long
files in parts. A real question for you, or a second stop in a row, ends the request as usual. The only thing that
stops a job on its own is the same step with the same result over and over, or the same failing call three times in eight steps (a miss, a read, the same miss again). It is warned once first, and only that same failing call made again after the warning stops it, with the reason shown on screen; doing something else carries on. Waiting on a
background build that is still running doesn't count. Every eight steps without a new checklist, the model is
reminded of the request (shortened to 600 characters) and the checklist so far, so a small model keeps sight of the job
deep into a long request.

Action receipts: every step that changes something (a file write or edit, a command that is not read-only, a call to
a connected server) leaves a small receipt next to the saved conversation, in `sessions/<project>/<id>.receipts.jsonl`
(private to you, like the conversation file). One line is written and flushed to disk before the step ("started") and
another after it ("completed" or "failed"). For a file change the receipt holds the file's name, the number of lines and
fingerprints of the file before and after, and never any of its text; a file name that looks like it holds a token is
replaced with `[hidden]` and that change is then reported as impossible to check. For a command or a server call it
holds the text, flattened to one line and cut in the middle if it is over 4,000 characters before it is looked at, and a result is cut to 200 characters.
These are replaced with `[hidden]`: values after `token`, `secret`, `password`, `passwd`, `passphrase`, `pass`, `pwd`,
`credential`, `api key`, `auth` or `cookie` names with `=` or `:` (a quoted value to its closing quote), the values
of `--password`, `--token`, `--secret`, `--api-key` and similar flags, `-p<value>` after `mysql` and the like, the value after `sshpass -p` and `docker login -p`, the text piped into `--password-stdin`, `gh secret set --body`, `aws_secret_access_key`, the user and password of `curl -u`, the password
in `scheme://user:password@host`, whole `Cookie:` and `Set-Cookie:` lines, `key`, `token`, `secret` and similar
values in a URL's query, bearer and basic values that look like a token (a digit, `=` or mixed case, 12 or more characters), the value after `Authorization:` for the Token, Bot, SSWS and Digest schemes, `git config` values for `credential.*` and `*.token`, well-known token prefixes (`sk-`, `ghp_`, `AKIA` and others) Discord bot tokens and any
other run of 32 or more letters, digits, `_` or `-` that holds both a digit and a letter. A 40 or 64 character hexadecimal commit hash
in a `git` command is kept so you can tell which commit it was, unless it sits in a web address before an `@`. Values are hidden to their end however long they are. Words such as `--pass 3`, `pass:` in a commit message and `-p` inside a quoted query may be hidden by mistake. Values of names ending in `key`, prefixed flags such as `--client-secret`, the password flags of `az login`, `twine`, `redis-cli`, `sqlcmd` and `sshpass`, JSON inside escaped quotes, Slack webhook paths and the NTLM, SharedKey and Hawk schemes are hidden too, and a `Cookie:` header is hidden up to the quote that opened it. Flags that take no value (`--ask-pass`, `--no-auth`) hide nothing, and `--with-token < file` keeps the redirect, and plain uses of key names (`primary_key=True`, `--key-file=`, `{key: .name}`) are kept. Other shapes may get through, so treat the receipt
file like the saved conversation. Looking-only steps leave nothing. A step that fails with an error is closed in the receipt at once. A step you stop with Esc or Ctrl-C
is marked stopped and, like one cut off by a crash, a power cut, a killed terminal or an unexpected error, is listed
when you resume that conversation, and says what it found. Steps you stopped are listed under their own calm line,
"Earlier you stopped N steps before they finished"; steps cut off by a crash get their own line after a blank line, "ArtyCode stopped before N steps finished". A step that raised an error while ArtyCode carried on is listed under "An error interrupted N steps" and is described as having ended with an error before its result was recorded, with some, all or none of its work done. For a file change it compares the file with its fingerprints and says that the
change did happen, did not happen, or may or may not have happened (the file matches neither); for a step you stopped
it words this as the file's present state ("the file is exactly as it was before the change") and never asks for a
redo. A command or a server call can't be checked, so it is marked uncertain and is never run again by itself: the model
is told not to repeat it and to ask you first, and the recorded text is shown to it in quotes as data. The same note
goes into the saved conversation before the step is marked as reported, so it can't be lost, and the model can't say an
uncertain step finished. A step is reported once. A crash during the very first step of a brand new conversation
leaves a receipt file but no saved conversation to resume, so nothing is reported for it. If the receipt file can't be
written, before or after a step, ArtyCode says so once and carries on (a step whose start couldn't be written is not checked on resume); a damaged line is skipped with a note.

The model's instructions come in short labelled sections (looking, changing files, tests, commands, working through a
job, finishing); guidance for tools that are only offered sometimes lives in those tools' own descriptions.

The finish check: when the model ends a request while the last test run it made in that request still fails (a
non-zero exit, or output such as `13 failed, 17 passed`, `FAILED (failures=2)` or `Tests: 2 failed`, so a pytest piped
through `tail` counts too), ArtyCode sends it back with that summary line and the end of the test output, asking it to
keep fixing or to explain clearly why the tests can't pass. A dim `Finish check:` line shows when that happens. It is
sent at most twice per request, the second time only if fewer tests fail than the first time, never in plan mode, and
not for a request you stopped. Set `finish_check` to `off` in the config file (or `ARTY_CLI_FINISH_CHECK=off`) to
turn it off.

Claim receipts: ArtyCode keeps a log of every step in the session (the tool, its file, command, address or query, and
whether it worked: a result that starts with `Error`, a refusal, a step you stopped or a command with a non-zero exit
code counts as not working). When the model finishes, each claim in its reply is matched to the exact step that backs
it, and a dim `Receipt:` line under the reply names that step. A claim that a file was changed (a change verb before
the file name, or a file listed under `Changed:`) needs a change to that same file that worked, or a command that worked
and names it; a change that worked on another file does not count, so in a two-file edit where one write failed, only
the written file is backed. A claim that tests pass shows the test command, its exit code, its scope (the files, `-k`
or `-t` selections it ran, or the whole suite) and its counts; it is not backed when that run failed, ran before the
last file change, ran only part of the suite while the reply says all tests pass, skipped tests that the reply calls
all passing or names as passing, or shows another number passed than the reply says. A claim that it searched, looked
up, fetched or read a page, ran a quoted command or installed something needs that kind of step to have worked (a
quoted command needs to have run to the end, whatever its exit code, and the exit code must be the one ArtyCode added
at the end of the result, never one printed by the command; a timed-out command, a stopped job and a job still running
back nothing; a page needs a fetch of that same address to have worked). A run that ran no tests (`[no test files]`,
`Ran 0 tests`, `running 0 tests`, `No tests found`) does not back "tests pass". Sentences that say something failed or
was not done, will be done next, tell you what to do ("update X", "the README says to edit X", "once X is updated"),
or sit inside a closed code block are not claims; a failure word in a side clause ("Fixed it, which failed on zero", "Fixed
it (it failed before)", "After the first edit failed I updated X") does not cancel a claim. Quoted text is not the reply's own
claim when it repeats a user message or a tool result, or sits after "says" or "message is". A history line such as
"Commit a1b2c3 updated X", "Changelog: fixed X" or "Version 2.1 fixed X" is skipped only when its commit, version or text
appears in the conversation; "You updated X" and "Someone fixed X" report history. "by <person>" hides a claim only when a
real agent follows ("by Sam", "by the previous author", "by someone", "by the generator"); any other "by" phrase ("by simply
adding a guard", "by default") is the reply's own method and keeps the claim. A quoted block after "The changelog says:" is
skipped only when the same line is in the conversation or that source was read. Lines inside a heredoc are not commands, unless it is fed to a shell or `ssh`. Install folders are compared lowercased and normalised (`./web`, `web/..`, an absolute `cd` into the project); a folder outside the project is unknown and matches by file name.
`pip3`, `sudo`, `bundle install` and `make install` back "I installed it" (no files); `npm --prefix web`, `-w` and `pnpm
--filter` back that folder's package.json, `dotnet add package` backs a `.csproj`; `git checkout` and `git restore` back
no change claim.
"All tests pass except X" is a partial report: it is backed only when some tests passed and the run's failures are the
ones the reply excepts (the failing test names, or a count such as "one"). After a successful install, "added it to
package.json" is backed only by `npm`, `yarn`, `pnpm` or `bun` `add`/`install` with a package and no `-g`, by `poetry add`,
`uv add`, `cargo add`, `go get` or `go mod tidy` (and their removals), for the files that tool writes, in the folder it ran in (never `requirements.txt`; `pip`, `brew`, `cargo
install` and dry runs back nothing). A file claim is backed by a command that names the file only when the command can
write (`cat`, `head`, `grep` and `git diff` cannot). A page claim covers the address the verb is about, not the pages the
sentence merely mentions; a "searched and found" claim is backed by an address in a successful search result. Dry runs
(`--dry-run`, `--dry_run`, `-n` for git, rsync and make, `DRY_RUN=1`) and runs that execute no tests (`--collect-only`,
`--no-run`, `--listTests`) back nothing. /rewind keeps every step that came before the request it goes back to and drops
the rest. If checking a reply fails for any reason, the check is skipped for that reply, a dim `Receipt check skipped` line says so, and the error is logged. Absolute
and `~/` paths count as file names. When a claim has no receipt, the model is sent back once per request with each such
claim and the step it found (a dim `Receipt check:` line shows it), and asked to correct its report; a claim still
without a receipt after that is shown as a red `No receipt:` line. Receipts hide secrets in commands and output, and
every line is printed without terminal escape sequences. Plan mode replies are not checked, and /clear and /rewind empty
the log. Claims are found in common English completion wording only (changed, updated, fixed, adjusted, tweaked, "tests
pass", "all checks pass" and similar); other languages, rarer paraphrases and a claim spread over two sentences get no
receipt and are not checked. Test commands it knows include pytest, unittest, jest, vitest, mocha, `npm`, `yarn`,
`pnpm`, `go`, `cargo`, `mvn`, `gradle`, `make test` and `make check`, and test scripts named `test.sh`. The same
`finish_check` setting turns this off.

Test runs are also compared within a request. When files were changed since the best run of the same test command so
far and the new run is worse (it fails where that run passed, by its exit code, so runners without counts such as
`go test` are understood; or, both failing, tests no longer run at all, as when a test file stops importing, or fewer
tests pass, or as many pass and more fail; a run that passes is never worse, so removing an obsolete test is fine),
the run's result tells the model so plainly, with both counts and the tests that newly fail, and a dim
`Tests check:` line shows it. From then on the model is also offered `undo_edits`, which puts the files back as they
were at that better run using `/undo`'s snapshots; it asks you first, every time, naming how many changes and which
files it would put back (**a** and **s** count as yes for that once and save nothing), is refused in plan mode, and
nothing is put back unless the model calls it.

Waiting for the model has no time limit. Connecting gives up after 30 seconds, but once connected ArtyCode waits as
long as the brain keeps the reply alive (Arty's brain sends a `: working` line every 15 seconds while a model loads or
writes), so a long task that keeps sending that line is never cut off. If nothing at all arrives for 120 seconds,
not even that line (the brain was restarted part way, say), the request ends with "Arty's brain stopped answering"
instead of waiting forever; send it again once the brain is back.

## Long conversations

The conversation size is estimated in tokens (about 3.5 characters each until the brain reports a real count: when its `usage.prompt_tokens` shows a prompt was bigger than estimated, the estimate is raised to match for the rest of the session, and a prompt within 10% of the window is noted on screen). The room kept for the reply is the `reply_tokens` the brain's model list reports for the model in use (the smallest listed when that model isn't there), or 2,048 tokens. When it no longer leaves room in the model's context
window (`context_tokens` if set, brought down to the window the brain reports for an Arty model so the plan matches what the engine gets, otherwise the `context_length` ArtyEngine reports for the model in use (with its `context_origin`: `request`, `setting`, `model`, `auto` or `default`; never above the brain's own size for that model, and refreshed after a minute), otherwise the size the brain reports for the model in use, then the smallest it lists, otherwise 12288 tokens) for the tool list and a full reply, older
results are hidden first, with no model call, once the conversation passes 90% of that room: each becomes one line
naming the step and what it showed (`[Hidden to save room: run_command pytest -q (3 failed, 9 passed, exit code 1).
...]`). Earlier reads of the same lines of a file that was read again or changed since go first, then all but the
newest run of a command and the long text of past writes and edits (shortened once), then the oldest results outside
the newest five steps, then outside the newest four, and so on, until the conversation is at 50% of the room. Calls and
their results stay in place, the newest step is never touched, the newest read, edit or miss of each file that was
changed is kept, and a file whose reads were all hidden has to be read again before it is edited. When that leaves no
read of the file changed last since its last change, that file is attached, numbered, to the newest result (it counts
as read), and the footer's context meter is measured again. Only if all that is not enough is it summarised. If the brain still refuses a conversation as longer than the model's window (a 413
`context_length_exceeded`, or a streamed reply ending in that error), the refusal is not shown as the answer: the
conversation is cut down harder and sent once more, and a second refusal ends the request with a message saying so. `/status` shows the
estimate. A handoff in the middle of a request keeps the request itself, the checklist, the changes made and the
commands run with what each showed, the end of the last command's output and the file changed last (numbered, so it
can be edited at once), then the work carries on; the conversation sent to the model to write the note has big tool
results and file contents shortened so it fits.

### Handoff notes and transcripts

The conversation is handed off when it reaches the room before a summary (the number `/status` and the footer show; on
a window of 32,768 tokens or more the handoff starts at 80% of it, so the note has room to be written), after the
pruning above has not been enough, or when you type `/compact`. A small window is handed off exactly where it was
summarised before, because there an early handoff costs more than it saves. It happens before the next call to the
model. One call writes a note for the model itself, with a fixed request that asks for these headings: Goal, Decisions
made, Current state of the files touched, What is next, Open questions and Commands that verify the work. The request
carries ArtyCode's own record of the files changed and of the latest tool results, and the note ends with that same
record. That list covers what the file tools changed; a command can change other files, and the note is asked to say so.

- The list of files changed is ArtyCode's live record of changes (so a refused write, a write in plan mode or one
  you `/undo`ne is not in it, and `/clear` starts it afresh, also after you resume the session). The note itself is cut
  to 12% of the room, and the instructions, the note, the pointer and what is kept word for word together land under 70%
  of the room.
- An automatic handoff before a request is skipped, with one line saying why (said once per session, again after
  /clear or a resume), when the instructions and pinned notes plus the smallest note would not land under 70% of the
  room or the last handoff has not been outgrown by 15% of the room; `/compact` still works. When the model refuses a request as too long, the conversation is always handed off
  (the note and what is kept shrink as far as needed), never skipped. While it runs
  before a request it says so and Esc stops it. Tool results the pruner shortened are saved in full in the transcript.
- If that call fails or comes back empty, a plain note is made from the records instead: the goal (your first
  request), the files changed and the last 10 tool calls with what each showed. The work carries on either way.
- The newest messages stay word for word, up to 6,000 tokens or a quarter of the room, whichever is less (never
  the whole conversation). A tool call is never split from its results. The system prompt, the project notes in it, the
  notes of subfolders and anything a SessionStart hook added are never dropped.
- The whole conversation before the handoff is saved first, as `transcripts/<session>-<number>.json` next to the
  project's saved conversations (the folder is private to you, mode 700, and each file 600). Text the receipt
  scrubber hides (keys, tokens, passwords, private key blocks) is hidden in the transcript too. If it cannot be
  written, the handoff still happens and the line says it was not saved.
- One line says what happened: `Compacted the conversation: freed about 9,400 tokens (4,100 of 14,500 in use now);
  the full transcript is saved at ...`. In `-p` and `serve` it goes where the other notes go (the error stream, or a
  `note` event); the `compacted` event of `serve` and remote control keeps its shape.
- After a handoff the model is offered `search_transcripts`, which searches every transcript of the project (not
  only this session's) and answers with short excerpts, each with its transcript and turn number. It asks nothing.
  `/transcripts <text>` does the same for you.

## When Arty is busy

When Arty's brain answers 429 or 503 (all its jobs are taken), or a gateway in front of it answers 502 or 504, ArtyCode
waits and tries again, about 1, 2, 4 seconds apart and then every 30 seconds, with a little randomness, or as long as
the brain's Retry-After asks (up to a minute), showing `busy, retrying in N s`. A connection lost part way through a
reply, or a brain that can't be reached after it has answered once, is retried the same way (`lost the connection to
Arty's brain (...), retrying in N s`), and the reply is asked for again, so a long job carries on where it was. This
goes on for up to 15 minutes before the request stops with the error; Esc or Ctrl-C stops it sooner. A brain that has
never answered since ArtyCode started is reported at once. When the brain's reply is its own "hit an error" note, or
it answers 500, it is tried three times in all before the error is shown.
