# The terminal interface

[Back to the README](../README.md)

On a terminal ArtyCode runs as its own full-screen interface (built on [prompt_toolkit](https://github.com/prompt-toolkit/python-prompt-toolkit),
with [Pygments](https://pygments.org) colouring code). It opens in the terminal's alternate screen: what was on the
terminal goes away while it runs and comes back when you leave, with `/exit`, Ctrl-D, Ctrl-C twice, or when it stops
on an error. The Arty logo and the session's details are the first thing in the conversation and scroll away as it
grows; the input box and the footer stay at the bottom of the terminal. On the way out it prints the command that
carries the chat on, once something has been asked:

```
Resume this chat: arty --resume 20261113-101500-123456
```

(`--project <folder>` is added when you started it for another folder.) A chat looks like this:

```
     ▄████▄
    ██▀  ▀██               ██
   ██   ▄▄▄██▄ ██▄████   ███████  ██    ██
  ██▄▄██▀▀  ██ ██▀         ██     ██    ██   ArtyCode 1.1.0
  ██▀       ██ ██          ▀█▄▄▄  ▀██▄▄███   coding
                                  ▄▄▄▄▄▄█▀

  model    arty/qwen3:14b
  folder   ~/calc-demo
  context  24,576 tokens
  mode     default: asks before it changes anything
  rules    off

  Esc stops a request · Enter while Arty works queues your next message
  ? for shortcuts · /help for every command · @ attaches a file
  No ARTY.md here yet: /init looks through the project and writes notes Arty reads every time.

› fix the add function in calc.py

✻ Thought for 1s
● Update the checklist
  └ 0 of 3 done
    ☐ Read calc.py
    ☐ Fix add
    ☐ Run the tests

✻ Thought for 1s
● Read calc.py
  └ 2 lines

✻ Thought for 1s
● Run python3 -c "for n in range(1, 41): print(f'line {n} of the long output')"
Run: python3 -c "for n in range(1, 41): print(f'line {n} of the long output')" → Yes
  └ line 40 of the long output (exit code 0)
    line 1 of the long output
    line 2 of the long output
    line 3 of the long output
    … +37 lines (ctrl+o or /last to see all)

✻ Thought for 1s
● Edit calc.py
    1  def add(a, b):
    2 -    return a - b
    2 +    return a + b
Edit calc.py? → Yes
  └ Edited calc.py +1 -1

✻ Thought for 1s
● Run python3 -c "import calc; assert calc.add(2, 3) == 6, 'add(2, 3) gave 5'"
Run: python3 -c "import calc; assert calc.add(2, 3) == 6, 'add(2, 3) gave 5'" → Yes
  └ AssertionError: add(2, 3) gave 5 (exit code 1)
    … 2 lines above (ctrl+o or /last to see all)
        import calc; assert calc.add(2, 3) == 6, 'add(2, 3) gave 5'
                            ^^^^^^^^^^^^^^^^^^^
    AssertionError: add(2, 3) gave 5

✻ Thought for 1s
● Update the checklist
  └ 3 of 3 done
    ☑ Read calc.py
    ☑ Fix add
    ☑ Run the tests

✻ Thought for 1s
● What I changed

  The bug was in calc.py: add subtracted instead of adding.

  • Fixed add so it returns a + b
  • Ran a quick check, which failed on purpose to show an error

  │ def add(a, b):
  │     return a + b

  Run the check again with python3 -m pytest.

Worked for 12s · 6 steps · ↓ 2.1k tokens


╭────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
│ › Ask Arty to fix, explain or build something                                                              │
╰────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
  default mode (shift+tab to cycle) · ? for shortcuts        arty/qwen3:14b · 2.0k / 19.6k · 90% context left
```

- **Header.** The Arty logo in block letters, in Arty's red, with `ArtyCode` and the version beside it, then the
  model, folder, context window, mode and rules, then two short tips. Under 60 columns the logo is a smaller one,
  and under 40 it is a single line.
- **Scrolling.** The conversation scrolls inside the interface, since the terminal's own scrollback isn't used while
  it runs: **PageUp** and **PageDown** move a page, the mouse wheel three lines. While you are scrolled back a line
  above the box says how many lines are below; sending a message, or a question from Arty, brings you back to the
  newest lines. The mouse is the interface's while it runs, so to select text with it hold **Shift** as you drag
  (most terminals).
- **Your messages** are drawn as a shaded block starting with `›`, so they stand out from what Arty writes.
- **Answers** are rendered as they stream: headings and `**bold**` turn bold, `` `code` `` and lists are drawn
  without their marks, and fenced code keeps its spacing behind a `│` with its syntax coloured.
- **Steps.** Each step is a `●` line in plain words (`Read greet.py`, `Run pytest -q`) with its result hung under it
  after `└`. The bullet turns green when the step went well and red when it failed. Command, search and listing
  output shows its first three lines and how many more there are (the last three for a failed command, where the error
  is); **Ctrl-O** or `/last` prints the whole result of the last step with output.
- **Docked terminal.** While a [docked terminal](usage.md#the-docked-terminal) runs, a panel above the status line
  shows its last lines. **Ctrl-T** takes its keyboard: the interface steps aside, what you type goes to the program and
  is never shown to the model, and **Esc** gives the keyboard back.
- **Edits** are shown as a diff with line numbers, removed lines red and added lines green, and the result line counts
  them (`└ Edited greet.py +1 -1`). In auto-edit mode, where nothing is asked first, the diff is drawn after the edit.
- **Status.** One line above the box shows a spinner, what is happening (`Thinking…` or the step), for how long, the
  tokens so far and that Esc interrupts. On a narrow window the details shorten before the label does.
- **The box** has a border and a placeholder, and grows as you type several lines. Under it the footer shows the mode,
  `? for shortcuts`, and on the right the model, the git branch, the tokens used out of the point where the
  conversation gets summarised (`2.0k / 19.6k`) and how much is left before that happens; on a narrow window the
  extras drop away first. After a turn that was slow mostly because the model had to read a lot of new prompt, it also
  says so, for example `slow: 9.0k new tokens read` (it goes at the next request, and is the first thing to drop when
  the window is narrow; `/context` has the numbers).
- **Shortcuts.** `?` in an empty box opens a panel of keys under it; Enter there shows `/help`, Esc or `?` closes it,
  and typing anything else closes it and keeps what you typed.
- **Typing while Arty works.** The box is always live. Enter while a request runs queues your message (shown as
  `queued: ...` above the box). A plain-text message is a steer: at the next safe point, after the step that is
  running (all its parallel tool calls) has finished and before the next request to the model, it goes in as a
  message marked as a mid-job correction, and Arty acts on it in the same request. A steer typed while the model is
  writing what would be its last answer is acted on too, before the request ends. Several steers typed before that
  point arrive together as one message, in the order you typed them (a background job that finishes then goes in the same message; at the last answer only your steers count, jobs keep their own rules). A message with an `@file` or `@folder` that exists in the project (so also a picture; `@dataclass` or an address is just text),
  a `/command`, `!command`, `# note` or `?` is not a steer: it waits and runs as the next request, one after another,
  and stays in the `queued:` list until it does (the line says `runs after this request`). The commands that only show
  something don't wait: `/help` (or `?`), `/status`, `/todos`, `/memory`, `/context`, `/skills`, `/helpers`, `/hooks`,
  `/permissions`, `/last`, `/learned`, `/rewind`, `/mode` and `/rules` with nothing after them, `/plan list`,
  `/plan models` and `/transcripts <text>` open at once in a panel over the box, apart from the reply that is being
  written, while Arty works on. Up, Down, PageUp and PageDown scroll it and Esc or `q` closes it. `/context` shows its
  numbers there without the slider. A command that changes something waits, `/diff` too (it stops background jobs
  before it reads), and so does every command of your own. A steer is only taken into the request that was running when you
  typed it; if that ended first, it runs as the next request. While Arty asks you a question (a permission, a
  choice), the box is not a steer: Enter answers the question and nothing typed then is queued. Steers are saved in
  the conversation like any other message, so `/resume` brings them back (an older ArtyCode showing a conversation saved with this one lists a steer as a request of its own). **Esc** stops the running request, keeping
  every step that finished (and what it showed) in the conversation and dropping only the unfinished one; the tool
  that was running is stopped with everything it started. What was queued stays queued and is held: nothing runs
  until you send a message (it goes behind what was held) or press Enter on an empty box (which sends them all). With
  an empty box, Esc takes the newest held message back into the box to edit it (clear the box to drop it).
  **Ctrl-X** sends what is queued now instead of at the next safe point: the running step is ended the way Esc ends one,
  and everything queued goes in straight away as the next message, in the order you typed it (a `/command`, `!command`
  or `# note` in between keeps its place and runs on its own). Text in the box is queued behind the rest and sent with
  it. The request that was running stays in the conversation with every step that finished. A file edit, a git
  step or a call to an MCP tool that isn't marked read-only finishes first, whether Arty or one of its helpers runs
  it, and so does a `/command` that is at work; helpers start no new ones meanwhile. The line then says what it waits
  for, for example `finishing the commit, then sending`, and Esc still stops at once. A queue held after Esc is sent by Ctrl-X too. It does nothing
  while Arty is idle, with nothing queued and an empty box, or while a question is on screen, which it never answers.
  The line shows `ctrl+x to send now` as long as something is queued; on a narrow window that hint goes first. **Ctrl-C**
  clears what you typed; on an empty line it asks once more and the second Ctrl-C leaves, dropping the queue.
  **Ctrl-D** on an empty line leaves.
- **Menus.** `/` opens a list of commands under the box that narrows as you type, each with what it does; after
  `/model`, `/mode` or `/rules` it switches to that command's choices (every model with what it does and the current
  one marked, the modes, the rules levels) and narrows as you type on; `@` completes file paths inside the project.
  Up and Down move through it, Tab or Enter takes the highlighted entry, Esc closes it. Enter on the bare command with
  nothing highlighted runs it: `/model` says `Loading models...` and opens the picker.
- **History.** Up and Down walk through earlier requests, kept per project between sessions (in the config folder's
  `history/`, readable only by you). **Ctrl-R** searches them.
- **Several lines.** Alt+Enter (or Ctrl-J, or a line ending in `\`) starts another line; pasted text of several lines
  stays one message.
- **Questions.** Permission questions, plan approval and the model list from `/model` are asked in a bordered panel
  that takes the box's place: move with Up and Down or press the answer's letter or number, Enter confirms, Esc
  refuses. Nothing is chosen until you pick, so Enter on its own does nothing. Keys that arrive in the first half
  second, or while you are still typing without a pause, are ignored, and a letter that is not one of the answers
  clears the choice: a sentence typed ahead while Arty works can never answer a question. The answer is then noted in the conversation (`Edit greet.py? → Yes`). "What should Arty do instead?" and
  plan feedback are typed in the box (what you were writing is put back afterwards). With remote control on, an answer
  from another device still wins or loses the same way as before.
- **Notices.** When a permission question is waiting, or a request finishes after more than 30 seconds, the terminal
  bell rings and, on Linux with `notify-send`, a desktop notice appears. Set `notify` to `off` in the config file (or
  `ARTY_CLI_NOTIFY=off`) to turn both off.
- **Resizing.** Making the window narrower or wider redraws the whole screen for the new width: long lines wrap
  again, and the header switches between the logo sizes.

`--plain` keeps the line-at-a-time prompt instead: a `›` between two rules with the mode bar under it, read with
readline on Linux (arrow keys and history work) and key by key on Windows. The plain prompt is also what you get
when output isn't a terminal, with `-p`, and when the interface can't start (it says why). It prints the same
`Resume this chat:` line when you leave, with the name you started ArtyCode as. Anything typed before a question is
shown there is thrown away when the question appears, so only an answer typed after it counts.

## Looks

Arty's own red on your terminal's background: the wordmark at the start, prompts, questions and the current model are
in Arty red (#e5383b, in 24-bit colour when `COLORTERM` says the terminal has it, the nearest of the 256 colours
otherwise). Errors are bold yellow so they never look like the accent; activity is dim; diffs are green
and red. Each step the model takes is one line after a red `●` in plain words (`Read greet.py`, `Run pytest -q`,
`Search for def greet in src`), with a short dim result under it (`└ 40 lines`, `└ 1 passed in 0.02s (exit code 0)`,
`└ Edited greet.py`, `└ Not done: you said no`); an error or a command that exits with a failure code is shown in the
error colour. The model still gets the whole result. `NO_COLOR`, or output that isn't a terminal, gives plain text.

The terminal interface keeps to the terminal's own foreground and background and a few colours that read on dark and
light themes alike: Arty red for the brand, the prompt and waiting steps, green and red for good and failed steps and
for diffs, cyan for code, dim for details. The only shading is your own messages, a grey block with its own text
colour so it reads on any background (a light one when `COLORFGBG` says the terminal is light). Windows Terminal
(`WT_SESSION`) gets 24-bit colour; `TERM=linux` gets the basic eight. With `NO_COLOR` the borders, bullets and layout
stay and every colour goes.
