# Tools

[Back to the README](../README.md)

| Tool | What it does | Asks first? |
|---|---|---|
| `read_file`, `list_files`, `search` | Read and find code in the project; a Jupyter notebook reads as numbered cells with their text output. A long file is read 250 lines at a time, headed with the lines shown and how many are above and below; the first window also lists the file's functions and classes with their line numbers so the next read can jump there. Searches stop at a size limit and say so, and a search whose pattern takes longer than 10 seconds (nested repeats such as `(a+)+` can) is stopped, by the time limit or by Esc, with an error telling the model to simplify it (matches found before the limit are kept; a big search is reported as a time limit with the files searched); only the first 5000 characters of a line are matched | Only outside the project folder |
| `search_code`, `impact` | One search by exact identifier or regular expression and by meaning, and a check of what calls a function (callers with `file:line`, tests that reach it, a note when approximate); both from the project map's cache ([how](usage.md#what-could-this-break-and-one-search-for-code)) | No |
| `edit_file`, `write_file` | Change or create files, keeping each file's line endings. An existing file has to be read first, and is refused if it changed on disk since; every write is atomic (a temporary file, then a swap). `write_file` only creates new files: for an existing one it answers with how to use `edit_file` instead, unless the call sets `overwrite: true` (the question then says Overwrite). When `old_text` doesn't match exactly, `edit_file` tries again ignoring spaces at line ends, then indentation, then curly quotes and long dashes, uses a match only if it is the only one, keeps the file's indentation, and says which way it matched. A made edit answers with the changed lines and three either side, numbered; a miss answers with the closest lines in the file, numbered (or, when `new_text` is already there, says the change is already made), and counts as reading the file, so the corrected edit applies at once; from the second miss on the same file it also carries the whole file as it is now, numbered, within the result budget (for a bigger file, the function around the closest match), with advice to replace the whole function (or, for a file of up to 200 lines, rewrite it). A change whose new text adds one of ArtyCode's own placeholders (`(N characters dropped to save room)`, a `[Hidden to save room` line or a `characters cut` line) is refused and the file left alone | Yes, showing the diff (`--auto-edit` skips this inside the project, except for anything in a `.arty` or `.git` folder: that is always asked about, because those files can make programs run) |
| `multi_edit` | Several edits to one file in one step, applied in order; all or nothing, so if one edit doesn't match exactly once nothing is changed. One question with the whole diff, and one `/undo` puts it all back | Yes, like an edit |
| `notebook_edit` | Replace, insert or delete one cell of a `.ipynb` notebook (a replaced code cell's old output is cleared). Offered once the project has a notebook or a request mentions one | Yes, like an edit |
| `run_command` | Tests, builds, git (bash on Linux, PowerShell on Windows). A command is stopped after `timeout_seconds` (120 unless the model asks for more, up to 1800, or `max_command_seconds`), and the result starts by saying it was stopped and isn't running any more, then says to run a server in the background or give a long build more time, before the output it printed. The output includes stderr, and long output is trimmed to its start and end. `cwd` runs it in a folder inside the project instead of the project folder. `background: true` starts it and returns at once; with `wake_on_exit`, `wake_on_match` (a short text) or `wake_when_quiet` (seconds) the model is told when the job ends, prints a matching line or goes quiet, instead of polling ([details](usage.md#background-commands-that-wake-the-model)) | Yes, except [look-only commands](permissions.md#look-only-commands) |
| `command_output`, `stop_command` | Read or stop a command started in the background (a dev server, a watcher, a long build). `command_output` waits up to `wait_seconds` (5 unless asked for more) for the job to finish, then returns what it printed since the last read; background commands end when ArtyCode does, also when its terminal is closed or it is sent SIGTERM (not after a SIGKILL) | No |
| `terminal_start`, `terminal_send`, `terminal_read`, `terminal_stop` | A docked terminal for programs that need a keyboard (a REPL, a login, an interactive installer): the program runs under a pseudo-terminal where `run_command` would run it (in the sandbox when that applies), you watch it live in a panel, and the model types into it and reads its output back as plain text (colours and cursor moves removed, at most 5000 lines kept, each read cut to the usual result size). At most 3 run at once; they last between requests and end with `terminal_stop`, with Esc while a request runs, or when ArtyCode ends. Not on Windows yet (run on Linux; macOS not tried); offered when a request mentions a REPL, a login, a password, a shell, ssh and the like ([details](usage.md#the-docked-terminal)) | Starting one: yes, the same question as a background `run_command`. A line typed into a shell (or a program that opens one, such as `ssh` or `sudo -i`): asked every time with yes or no only, with warnings for lines that change the shell, continue, rerun history or may run as root; refused outright in auto, allow-all, for helpers and with no keyboard (`-p`, ACP, `serve`), where only Ctrl-C, and Ctrl-D on an empty line, go through. Shell text is refused when the terminal's line settings changed since it started (`stty`, or a shell with its own line editor such as `zsh`, `fish` or one reached through `ssh`), when the line would pass what the terminal keeps (4095 bytes on Linux, 1024 on macOS), or when it holds characters that don't show. A line typed into any other program: yes, once per terminal if you say always (which lets every later line run), with deny and ask rules still checked per line. In auto mode, typing into a program started outside the sandbox asks. Reading and stopping: no |
| `terminal_handover` | Hands you the keyboard of a docked terminal for a password, a 2FA code or a login. What you type goes straight to the program and is never shown to the model, saved or logged; the model only learns that you typed and handed it back, and sees the output after. Esc gives the keyboard back. Refused with a clear message in `-p`, the JSON outputs, editors (ACP) and `serve`, where there is no keyboard | No |
| `search_transcripts` | Search the saved transcripts of earlier, handed-off parts of this project's conversations ([how they are made](long-jobs.md#handoff-notes-and-transcripts)). Offered once a transcript exists. Every word of the query must appear; the answer is a few short excerpts with the transcript and turn number | No |
| `todo_write` | A checklist for jobs with several steps, drawn with boxes under the step each time it changes (☐ to do, ☑ done) and kept for `/todos` | No |
| `web_fetch` | Read a public web page (documentation, an issue), marked as information rather than instructions. The name is looked up once for each step (redirects included), every address it gives must be public, and the connection goes to that checked address while the request and the certificate check still use the name, so a name that answers differently the second time can't reach this computer or your network; when a name has several checked addresses they are tried in order, each with the 30 second limit, so a name with many addresses that don't answer can keep it waiting that many times over. Addresses that are not public include loopback, private, link-local and carrier-grade (`100.64.0.0/10`) ranges, 6to4 and Teredo; an IPv4-mapped (`::ffff:0:0/96`) or NAT64 (`64:ff9b::/96`) address counts as the IPv4 address it carries. The `http_proxy` and `https_proxy` settings are not used, so web_fetch doesn't work where the web can only be reached through a proxy | Yes, once per site with **a** |
| `web_search` | Search the web through your Arty brain's own search (its `research__web_search` tool, so no other search key is needed); titles, links and snippets, marked as information rather than instructions. Helpers can search too | Yes, once per session with **a** (also in plan mode, since it changes nothing) |
| `view_image` | Looks at a picture in the project (PNG, JPEG, WebP, GIF) with your Arty brain's vision model and answers a question about it (below) | Only outside the project folder |
| `screenshot` | Opens a page (a local dev server, an HTML file in the project, any web address) in a headless browser, saves screenshots and reports the status, console errors and failed requests (below) | Not for this computer or a project file; other addresses yes, once per site with **a** |
| `http_check` | GET or HEAD an address, including localhost and home-network services, with an optional expected status and text (below) | Not for this computer; other addresses yes, once per site with **a** |
| `run_tools` | Only for a model with [Code Mode](usage.md#code-mode-several-tool-calls-in-one-script) turned on: runs a short script in a small part of Python that calls several tools and gives back only its answer and a one-line list of the calls | A rule or hook on `run_tools` itself applies first; then each call in the script asks exactly as it would on its own |
| `explore` | A helper with its own fresh conversation that looks through the project and reports back; up to four run at once. A helper keeps its conversation inside the window: once it is too long, older results it has read again or no longer needs are dropped | It can only look |
| `helper` | Hands a job to one of your own [helpers](helpers.md) | Depends on the helper's tools |
| `skill` | Loads one of your [skills](skills.md) when the job matches it | No |
| `mcp__<server>__<tool>` | Tools from your [MCP servers](mcp-servers.md) | The first use of each server asks; after that, tools the server marks read-only don't, the others do |

## How much of a result the model sees

Every tool result the model sees is cut to about a quarter of the room the conversation has before it is summarised (about 16,000 characters on a 24,576-token window); `read_file` says where to read on, so a long file is read in windows. An `@file` attachment is read the same way.

## When a model gets a tool call wrong

Small models often send tool calls that are nearly right. ArtyCode repairs the ones it can read without guessing, and
tells the model plainly about the rest, so it can try again.

- **Repaired quietly:** arguments with a trailing comma, single quotes, a raw newline inside a text value, a code
  fence around them, a missing closing brace or bracket at the very end, or JSON sent as text inside text; a tool name
  in the wrong case or spelled slightly differently (`Read_File`, `readFile`, `read_fil`); a parameter name that
  differs from the tool's own only by case or separators (`filePath`, `file-path`, `FILE_PATH` for `file_path`).
  A tool name is only changed when exactly one tool matches; two close candidates, none, or a name that is a real
  tool name with something added (`no_read_file`) are left alone. Parameter names are never matched by spelling, so
  `no_overwrite` is never read as `overwrite`. A text value cut off in the middle is never
  completed.
- **Never widened:** a repaired call is exactly the call the model meant, with the same tool and the same
  arguments, and it meets the same permission checks, rules and hooks as any other call. The conversation keeps the
  repaired form.
- **Told back:** anything else comes back to the model as a tool error that says what was wrong and the shape the
  tool expects (`Expected arguments for read_file: {"path": text (required), ...}`), or, for an unknown tool name, which
  tools it has.
- **Empty replies and replies cut by the length limit:** a reply with no text and no tool call is retried up to
  twice with a short nudge, and a reply cut off by the length limit is thrown away (its half-written calls are never
  run) and retried up to three times in smaller steps. After that ArtyCode stops and says so.
- **Text format:** when a model's tool calls fail three times in a session (calls that cannot be read, unknown tool
  names), or the server says the model takes no tools, ArtyCode switches that session to a simple text format and
  says so once. The system prompt then lists the tools, and the model writes a call as a fenced block tagged `tool`
  holding one JSON object, `{"name": "read_file", "arguments": {"path": "app.py"}}`, and gets the result in the next
  message. These blocks go through the same repair and the same permission checks. A block that still cannot be read
  is told back, and after three of those in a row ArtyCode stops. ArtyCode saves the choice for that model as
  `tool_format: "text"` in its `model_overrides` entry (see [Configuration](configuration.md)), so the next session
  starts in the text format.
- **No false "done":** when a turn ends and the last step was a call that could not be read or repaired (bad
  arguments, an unknown tool, arguments of the wrong type), the final message ends with a line saying it did not
  finish and which step failed, and the same line is shown as a note. Ordinary tool errors (a missing file, a failed
  edit) are not flagged here: the model usually explains them, and a failed file change is covered by the existing
  check of claims against what was really done. The count that triggers the text format only counts calls that cannot
  be read or name no tool, in a row, per model; a helper counts for itself.

## Pictures, pages and live checks

Three look-only tools let the model see what it built and check that a service answers. None of them changes the
project or sends anything but a plain request, and plan mode and helpers can use them too. `http_check` is always
offered; `view_image` and `screenshot` are offered once the project has web pages or pictures (HTML, CSS, JSX, Vue,
Svelte, PNG, JPEG and the like) or a request mentions a page, a picture, a screenshot, the layout or the like. A tool
offered once stays offered for the rest of the session, and the list is only decided between requests, never in the
middle of one, so the brain can keep reusing what it already read.

- `view_image` reads a picture in the project and asks the brain's vision model about it directly (the
  `X-Arty-Direct-Vision` path, so the answer is about the picture, not a chat). Pictures over 1280 pixels on a side,
  over 5 MB, or GIFs (first frame) are first redrawn as a smaller PNG in the headless browser below, so a local 9B
  vision model gets a sensible size; without a browser, a picture under 5 MB is sent as it is. The answer is marked
  as information, not instructions.
- `screenshot` opens an address (`localhost:8000` works without `http://`) or an HTML file in the project in headless
  Chrome, Edge or Chromium, at 1280 by 800 and at a 390 by 844 phone size unless `width` (and `height`) is given.
  The pictures go to `.arty/screenshots/` (that folder ignores itself in git), and the result gives the HTTP status,
  the title, console errors, uncaught errors, failed or 4xx/5xx requests and the start of the visible text. With
  `question`, each screenshot also goes through `view_image`. The browser runs with a throwaway profile in the temp
  folder, never your own, with no extensions or sound, and the profile is deleted when the shot is done. An HTML file
  is opened with every network request sent nowhere, this computer's addresses included (the result lists them as
  failed requests), so a project page can't send anything out; a page from a local server loads what it asks for,
  as in a normal browser.
  The browser
  is found on the PATH (Chrome, `chromium`, `microsoft-edge` and others), where Windows and macOS install Chrome,
  Edge and Chromium, or at `ARTY_BROWSER`; without one, `screenshot` isn't offered.
- `http_check` sends a GET or HEAD (no request body, no saved headers or keys) and returns the status, the time,
  the main headers and the start of the body. `expect_status` and `expect_text` add a PASS or FAIL line, redirects
  are reported instead of followed, and `verify_tls: false` accepts a home server's self-signed certificate.
  Unlike `web_fetch`, it reaches home-network addresses.

Addresses on this computer (`localhost`, `127.0.0.1`, `::1`) and files in the project need no OK. Home-network and
public addresses ask like `web_fetch` (**a** covers that site for that tool until you quit, **s** saves a rule such
as `http_check(http://your-arty-host:8000/*)`), and a file outside the project asks too. Deny rules are matched
against the full address, so `screenshot(http://localhost:9000/*)` also stops `localhost:9000/admin`.
