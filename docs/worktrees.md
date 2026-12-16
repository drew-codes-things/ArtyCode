# Worktrees

[Back to the README](../README.md)

A git worktree is a second working folder of the same repository, on its own branch. ArtyCode can start a task in a
fresh one, so the work stays away from your own folder until you merge it, and two sessions (or two helpers) can edit
at the same time without treading on each other.

## Where they go

Every worktree ArtyCode makes sits in a folder beside the project, never inside it, and gets a branch of the same name
under `arty/`:

```
~/code/shop/                          your project (the main working folder)
~/code/shop.worktrees/fix-login/      the worktree fix-login, on branch arty/fix-login
~/code/shop.worktrees/task-3f9a1c/    a worktree named for you
```

A new worktree starts from the last commit of the folder you are in. Changes you have not committed are not in it.
ArtyCode notes the branch you were on (in the repository's git settings, as `branch.arty/<name>.arty-base`), and that
is the branch finishing merges into later. When you work in a subfolder of the project, the session in the worktree
works in the same subfolder there.

Names are 1 to 40 letters, digits, `.`, `_` or `-`, starting with a letter or digit, without `..` and not ending in
`.lock` or `.`. `HEAD` and Windows device names (`con`, `nul`, `prn`, `aux`, `com1` to `com9`, `lpt1` to `lpt9`, in
any case and with or without an extension) aren't allowed. An existing branch or folder is never reused for a new
worktree: pick another name, or open the worktree that already has it.

## Starting and switching

```bash
arty --worktree=fix-login        # chat in the worktree fix-login (made if it isn't there yet)
arty --worktree                  # a new worktree with a made-up name
arty --worktree=fix-login -p "fix the login test"   # ask once, working in the worktree
```

A name always goes after `=`. `arty --worktree "fix the login test"` makes a new worktree with a made-up name and asks
the question there; it never takes the question as a name.

In the chat:

| Command | What it does |
|---|---|
| `/worktree` or `/worktree list` | The worktrees ArtyCode made for this repository: name, branch, `clean` or how many uncommitted changes, folder, and which one this session is in |
| `/worktree new [name]` | Make a worktree and carry on there in a fresh conversation |
| `/worktree open <name>` | Carry on in an existing worktree in a fresh conversation. A branch ArtyCode kept when it removed the folder gets a fresh folder |
| `/worktree finish [name]` | Merge a worktree back or leave its branch, then offer to remove its folder (without a name: the worktree this session is in) |

Moving to another folder ends the current conversation (it stays saved, and `/resume` finds it again in its own
folder) and starts a new one there. A worktree is a different folder, so if the project has its own setup (`ARTY.md`,
hooks, MCP servers and the rest) ArtyCode asks you to trust it there too.

## Finishing

`/worktree finish` first checks the worktree. With uncommitted changes or new files it stops and says so: commit them
there first (ask Arty in that worktree, or run `git -C <folder> commit` yourself), or put them back. Nothing is merged
or removed in that case. Otherwise it asks:

- `m` merges the branch into the branch the worktree was made from, by fast-forward only, in the folder where that
  branch is checked out. A worktree made from another worktree's branch merges into that branch, never straight into
  the main folder's. Before asking, ArtyCode lists the commits the merge would bring (the first 20, and how many more).
  If that branch has moved on since, git refuses and nothing changes; merge or rebase it yourself, then finish again.
  A worktree made while the folder wasn't on a branch, or whose branch isn't checked out anywhere now, isn't offered
  `m`; the reason is shown.
- `k` keeps the branch unmerged for later.
- `n` (or Enter) leaves everything as it is.

Then, when the worktree folder is clean, it asks whether to remove the folder. Only a yes removes it, with
`git worktree remove` (which itself refuses a folder with changes). Ignored files in it, such as build output, go with
it. A branch is deleted only after it was merged, with `git branch -d`, which refuses a branch with work that isn't
merged. A kept branch is never deleted, and `/worktree open <name>` or `--worktree=<name>` makes a folder for it again.
Without a terminal to answer in, nothing is merged or removed.

A fast-forward updates the files in the folder it lands in. Git never overwrites files you have changed or new files it
doesn't ignore, but a file the branch adds that the target folder ignores (one added on the branch with `git add -f`,
say) replaces an ignored file of the same name there, such as a local `.env`. Look at the listed commits first when
that matters.

Finishing the worktree this session is in takes the session back to the folder its branch merges into (the main
folder when that isn't known) in a fresh conversation.

## Helpers in their own worktrees

A [helper](helpers.md) that may change files can be handed a job with `worktree: true` (the model asks for it when
several helpers should edit at once, or when you tell it to). Such a helper gets a fresh worktree named
`helper-<name>-<random>` and works there: a change to a file in your own folder counts as a change outside its
project, which is asked about as usual (allow-all asks nothing, as everywhere). The worktree starts from the last
commit of the session's folder, on the session's branch: edits the session hasn't committed are not in it, so commit
them first when the helper needs them. The helper works in the same subfolder as the session, with the same lint
checks, working rules, receipts and finish checks. Background commands it starts stop when it finishes (or when the
session ends first). When it is done, the model is told the folder and branch, so it can look at the changes with
`git -C <folder> diff`, commit them there, and you can merge them into the session's branch with
`/worktree finish <name>`. A helper that changed nothing and committed nothing leaves nothing behind: its folder and
branch are removed. If its folder holds files git ignores (a build folder, say), it is kept instead, and the helper's
result names those files and says how to remove the worktree once you have looked at them. In auto mode a helper
can't use a worktree, because auto's checks of what commands changed cover the session's own folder only; the model is
told to hand it the job without one. In plan mode, and for helpers that only look, the switch does nothing.

## Git safety

Every git command for worktrees runs the way ArtyCode runs git everywhere: the project's hooks and the programs its git
settings name (fsmonitor, filters, diff and merge drivers, credential helpers and the like) are switched off, and a
setting that names a program ArtyCode can't switch off stops the command. ArtyCode never pushes, never fetches, never
uses `--force`, and never deletes a branch that holds work not merged into the branch it was made from (recorded
when the worktree is made).

With the sandbox on, or in auto mode, a session in a worktree ArtyCode made (other than the sandbox's copy, below) may
write the parts of the repository's
shared git data a commit needs: objects, branches (`refs`), logs and its own worktree's entry (its index and `HEAD`),
so `git add` and `git commit` work there, also from a subfolder of the worktree. Everything else in the shared git
folder stays read-only: hooks, `config`, `info`, `HEAD` and the rest of the main folder's state, submodules, the other
worktrees' entries, and the files that link this worktree to the repository. ArtyCode's own file tools in auto follow
the same lines. git prints `Unable to create '.../packed-refs.lock'` after a commit there, since it tries to lock that
file in the read-only shared folder even when nothing is packed; the commit is made, and deleting a branch or tag fails.

ArtyCode decides this once, when the session starts, and only for a worktree it made itself (on an `arty/` branch with
a recorded base, in the `<project>.worktrees` folder) whose entry in the repository points back at it. A `.git` file
written later, in a folder that isn't a git repository or in a subfolder, gives a sandboxed command no access to
another repository's git data. If one of the shared parts is a link to somewhere else, the shared git data stays
read-only as a whole, and commits in the worktree fail with a read-only error.

## The sandbox's copy

With the sandbox on Linux, a session works in a copy of the project, which in a git repository is a worktree made
the same way, named `review-<key>` on the branch `arty/review-<key>` ([Working in a copy](checks-and-sandbox.md#working-in-a-copy-review-then-apply)).
It differs from the worktrees above: the shared git data stays read-only as a whole inside the sandbox, so nothing is
committed there; its changes come back with `/apply` as plain file changes, never by a merge run in it; and ArtyCode
removes it itself (its folder first, then `git worktree remove --force` for the entry and `git branch -D` for its
branch, only while the branch still points where the copy started) when you `/discard` it or when a copy with no
changes is made again at the next start. A branch that moved on is left alone and the start stops with a note.
