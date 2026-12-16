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

Names are 1 to 40 letters, digits, `.`, `_` or `-`, starting with a letter or digit, without `..` and not ending in
`.lock` or `.`. An existing branch or folder is never reused: pick another name, or open the worktree that already has
it.

## Starting and switching

```bash
arty --worktree fix-login        # chat in the worktree fix-login (made if it isn't there yet)
arty --worktree                  # a new worktree with a made-up name
arty --worktree fix-login -p "fix the login test"   # ask once, working in the worktree
```

In the chat:

| Command | What it does |
|---|---|
| `/worktree` or `/worktree list` | The worktrees ArtyCode made for this repository: name, branch, `clean` or how many uncommitted changes, folder, and which one this session is in |
| `/worktree new [name]` | Make a worktree and carry on there in a fresh conversation |
| `/worktree open <name>` | Carry on in an existing worktree in a fresh conversation |
| `/worktree finish [name]` | Merge a worktree back or leave its branch, then offer to remove its folder (without a name: the worktree this session is in) |

Moving to another folder ends the current conversation (it stays saved, and `/resume` finds it again in its own
folder) and starts a new one there. A worktree is a different folder, so if the project has its own setup (`ARTY.md`,
hooks, MCP servers and the rest) ArtyCode asks you to trust it there too.

## Finishing

`/worktree finish` first checks the worktree. With uncommitted changes or new files it stops and says so: commit them
there first (ask Arty in that worktree, or run `git -C <folder> commit` yourself), or put them back. Nothing is merged
or removed in that case. Otherwise it asks:

- `m` merges the branch into the branch the main folder is on, by fast-forward only. If the main branch has moved on
  since, git refuses and nothing changes; merge or rebase it yourself, then finish again.
- `k` keeps the branch unmerged for later.
- `n` (or Enter) leaves everything as it is.

Then, when the worktree folder is clean, it asks whether to remove the folder. Only a yes removes it, with
`git worktree remove` (which itself refuses a folder with changes). Ignored files in it, such as build output, go with
it. A branch is deleted only after it was merged, with `git branch -d`, which refuses a branch with work that isn't
merged. A kept branch is never deleted. Without a terminal to answer in, nothing is merged or removed.

Finishing the worktree this session is in takes the session back to the main folder in a fresh conversation.

## Helpers in their own worktrees

A [helper](helpers.md) that may change files can be handed a job with `worktree: true` (the model asks for it when
several helpers should edit at once, or when you tell it to). Such a helper gets a fresh worktree named
`helper-<name>-<random>` and works there: a change to a file in your own folder counts as a change outside its
project, which is asked about as usual (allow-all asks nothing, as everywhere). When it is done, the model is told the folder and branch, so it can look at the changes with
`git -C <folder> diff`, commit them there, and you can merge them with `/worktree finish <name>`. In auto mode a helper
can't use a worktree, because auto's checks of what commands changed cover the session's own folder only; the model is
told to hand it the job without one. In plan mode, and for helpers that only look, the switch does nothing.

## Git safety

Every git command for worktrees runs the way ArtyCode runs git everywhere: the project's hooks and the programs its git
settings name (fsmonitor, filters, diff and merge drivers, credential helpers and the like) are switched off, and a
setting that names a program ArtyCode can't switch off stops the command. ArtyCode never pushes, never fetches, never
uses `--force`, and never deletes a branch that holds work not merged into the main folder's branch.

With the sandbox on, or in auto mode, a session in a worktree may write the repository's shared git data the way a
session in the main folder may write its own `.git`: objects, branches, logs and its own worktree's index and `HEAD`,
so `git add` and `git commit` work there. The repository's hooks, `config` and `info`, the other worktrees' entries,
and the files that link this worktree to the repository stay read-only. If one of those is a link to somewhere else,
the shared git data stays read-only as a whole, and commits in the worktree fail with a read-only error.
