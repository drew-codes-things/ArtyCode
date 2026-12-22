# Local API (`arty-cli serve`)

[Back to the README](../README.md)

`arty-cli serve` lets other programs on this computer drive ArtyCode: start a session in a project, send it requests,
follow what it does as a stream of events, answer its permission questions, stop it and end it. It is a small HTTP
server that listens on `127.0.0.1` only, and every request needs a key.

```bash
cd my-project
arty-cli serve                       # http://127.0.0.1:7787/v1, sessions work in this folder
arty-cli serve --port 0              # any free port (printed at the start)
arty-cli serve --permission-mode plan --max-sessions 2
arty-cli serve key                   # where the key is and how to read it
```

## The key

The first `serve` makes a random key and keeps it in `serve.key` in ArtyCode's settings folder
(`~/.config/arty-cli/serve.key`, `%APPDATA%\arty-cli\serve.key` on Windows), readable only by you (mode `600` on Linux and macOS, an access list of your own on Windows). The key
itself is never printed or logged; ArtyCode says where it is and how to read it:

```bash
KEY=$(cat ~/.config/arty-cli/serve.key)
```

Send it with every request as `Authorization: Bearer <key>`. It is compared in constant time. A key file that others can
read, that isn't yours, that is a link, or that holds fewer than 32 characters stops the server with a reason. To get a
new key, stop the server, remove the file and start it again.

## What the server allows

- **One project.** Sessions work in the folder `serve` was started in (or `--project`). Trust works as without a
  terminal: a folder you haven't trusted in the terminal doesn't get its own notes, commands, skills, helpers, hooks or
  MCP servers. Start ArtyCode there in a terminal once to trust it.
- **A mode ceiling.** `--permission-mode` (default `default`) is the mode sessions start in and the most any of them
  may use. A session may ask for the same mode or a narrower one, in the order `plan`, `default`, `auto-edit`, `auto`,
  `allow-all`; asking for more is refused with `403`.
- **Questions as in the terminal.** Each mode asks exactly what it asks in the terminal, and each question becomes a
  `permission` event that you answer with allow or deny. An answer is only ever yes or no for this one step: the API
  can't say "don't ask again" or save a permission rule. Approving a plan leaves plan mode for `default` only when the
  ceiling allows `default`; otherwise the plan stays unapproved and a `status` event says why.
- **Requests are plain requests.** Text sent to a session always goes to the model. `/mode`, `/remote` and other
  slash commands, `!command` and `# note` are not run, so the API can't change the mode or run a command past the
  questions.
- **Limits.** Bodies up to 256 KB, prompts up to 200,000 characters, `--max-sessions` sessions running at once
  (default 4, at most 32; `429` when full), 32 connections at once and 16 from one address (`503` beyond; every
  program on this computer counts as one address, whichever loopback address it uses, `127.0.0.2` or `::1`
  included), and about 2 requests a second per client with bursts up to
  60 (`429` with `Retry-After`). Requests without the right key have an allowance of their own, where each costs ten,
  so wrong keys never slow down a client that has the right one. A request's headers and body must arrive within 15
  seconds (`408`, or the connection is closed).
- **No browsers.** There are no CORS headers, and a request that carries `Origin`, `Sec-Fetch-Site` or
  `Sec-Fetch-Mode` (as web pages send) is refused with `403`. The `Host` header must be `localhost` or a loopback
  address (with this server's port, if given), which stops a web page that rebinds its own name to `127.0.0.1`
  (`421`). Every body must be `application/json` with a `Content-Length`.
- **No keys from the server.** Responses carry the session's own events and short notes (with secret-looking values
  hidden). The server never adds the key, Arty's API key or the keys of outside servers to a response. A session's
  own tool results are passed on as they are, as in the terminal: if you allow a command or a read that prints a key
  (under `allow-all`, say, which asks nothing), the result shows it.
- **Only this computer.** `--host` takes an IP address. One that other computers can reach (such as `0.0.0.0`) is
  refused unless you also give `--allow-remote`; then any IP address is accepted in `Host`, but names other than
  `localhost` still are not. The traffic isn't encrypted, so an SSH tunnel to `127.0.0.1` is the safer way to reach it
  from elsewhere.

Each session runs as its own ArtyCode process with the project as its folder. That process never loads Python code
from the project, from temporary folders, or from `PYTHONPATH` folders that don't exist yet, and the server warns when
it starts if ArtyCode's own code is inside the project (run it from an installed copy then). Ctrl-C (or `SIGTERM` or `SIGHUP`) stops
the server and ends every session at once; a session still working is told to stop first, given 5 seconds, then
stopped. Ending a session drops the prompts still waiting in its queue and stops the commands it started, background
ones too. On Linux the server also stops any command a session left behind when its process ended some other way.
That last sweep is best effort: it finds the commands by a mark in their environment, so a command that starts a
program in a new session without that mark (`env -u ARTY_API_SESSION setsid ...`) is not found and keeps running.

## Endpoints

All paths start with `/v1`. Errors come back as `{"error": "..."}` with a fitting status.

| Method and path | Body | Answer |
|---|---|---|
| `POST /v1/sessions` | `prompt` (optional first request), `mode`, `model`, `resume` (a conversation id), all optional | `201` `{"id", "mode", "events"}` |
| `GET /v1/sessions` | | `200` `{"sessions": [...]}`: `id`, `state` (`starting`, `idle`, `working`, `ended`), `mode`, `model`, `conversation_id`, `created`, `pending_approvals`, `exit_code`, `events` (number of the last event) |
| `GET /v1/sessions/<id>` | | `200` one session, as in the list |
| `GET /v1/sessions/<id>/events` | | `200` a server-sent event stream; `?after=<n>` or `Last-Event-ID` starts after event `n` |
| `POST /v1/sessions/<id>/prompt` | `{"text": "..."}` | `202`; requests queue and run one after another |
| `POST /v1/sessions/<id>/approvals` | `{"request_id": "...", "allow": true}` | `202`, or `404` when no such question is open |
| `POST /v1/sessions/<id>/interrupt` | `{}` | `202`; stops the running request as Esc does, keeping what finished |
| `DELETE /v1/sessions/<id>` | | `202`; ends the session, dropping queued prompts (its conversation stays saved, `resume` carries on with it) |

The last 5,000 events of a session are kept, so a stream opened late (or again) starts from the beginning or from
`after`. The 20 most recent ended sessions stay in the list.

## Events

Every event is one JSON object, sent as `id: <n>`, `event: <type>` and `data: <json>`. The ones the model's work
makes are the same as `--output-format stream-json` ([Use](usage.md#output-for-scripts)):

| `type` | When | Fields |
|---|---|---|
| `system` | first, once | `subtype: "init"`, `session_id` (the conversation id), `model`, `cwd`, `permission_mode`, `tools` |
| `user` | a request starts | `text` |
| `text` | each piece of the answer as it arrives | `text` |
| `tool_use` | the model calls a tool | `id`, `name`, `input` |
| `tool_result` | the tool has finished | `tool_use_id`, `name`, `content`, `is_error` |
| `permission` | a question waits for you | `request_id`, `kind` (`permission`, `plan` or `keep` for auto mode's keep-or-put-back), `question`, `details` (the diff or plan), `text` |
| `permission_answered` | the question is settled | `request_id`, `allow`, `by` |
| `result` | a request is over | `is_error`, `result`, `session_id`, `model` |
| `status` | the mode changed, or something to know | `text`, sometimes `mode` |
| `error` | a request stopped early | `text` (for example `Stopped by the API.`) |
| `compacted` | the older conversation was handed off | `text` (the handoff note; the transcript location is in the `note` event) |
| `note` | a line ArtyCode would have shown in the terminal | `text` |
| `ended` | the session's process ended | `exit_code` |

## With curl

```bash
KEY=$(cat ~/.config/arty-cli/serve.key)
API=http://127.0.0.1:7787/v1
AUTH="Authorization: Bearer $KEY"
JSON="Content-Type: application/json"

curl -s -H "$AUTH" -H "$JSON" -d '{"prompt": "add a test for parse_config"}' $API/sessions
# {"id": "1f0c...", "mode": "default", "events": "/v1/sessions/1f0c.../events"}

curl -sN -H "$AUTH" $API/sessions/1f0c.../events
# id: 1
# event: system
# data: {"type": "system", "subtype": "init", ...}
# ...
# event: permission
# data: {"type": "permission", "request_id": "258a6bdbb130", "kind": "permission", "question": "Write tests/test_config.py?", ...}

curl -s -H "$AUTH" -H "$JSON" -d '{"request_id": "258a6bdbb130", "allow": true}' $API/sessions/1f0c.../approvals
curl -s -H "$AUTH" -H "$JSON" -d '{"text": "now run the tests"}' $API/sessions/1f0c.../prompt
curl -s -H "$AUTH" -H "$JSON" -d '{}' $API/sessions/1f0c.../interrupt
curl -s -H "$AUTH" $API/sessions
curl -s -X DELETE -H "$AUTH" $API/sessions/1f0c...
```

A session that should only look and plan: `-d '{"prompt": "how would you split cli.py?", "mode": "plan"}'`. To carry
on with an earlier conversation of this project: `-d '{"resume": "20261216-115856-609284"}'`.
