# Configuration

[Back to the README](../README.md)

These environment variables override the file: `ARTY_URL`, `ARTY_REMOTE_URL`, `ARTY_API_KEY`,
`ARTY_ACCESS_CLIENT_ID`, `ARTY_ACCESS_CLIENT_SECRET`, `ARTY_OUTSIDE_URL`, `ARTY_OUTSIDE_KEY` (a remote
server's address and key, `outside_url` and `outside_key` in the file), `ARTY_CLI_MODEL` and `ARTY_CLI_FINISH_CHECK`
(`on` or `off`, the [finish check](long-jobs.md#long-jobs)). Two optional limits can be set the same way,
as `context_tokens` and `max_command_seconds` in the file or `ARTY_CLI_CONTEXT_TOKENS` and
`ARTY_CLI_MAX_COMMAND_SECONDS`: the model's context window (unless set, the `context_length` ArtyEngine reports for the model in use when the brain's model list carries it with a `context_origin` (never above the size the brain itself reports for that model, and asked again after a minute), else the size the brain's model list reports for the model in use, else the smallest it lists, or 12288 tokens for a brain that doesn't say; ArtyEngine works that length out from the free memory when nothing asked for a size, and `/context` says which of these gave the number) and the
longest one command may run (1800 seconds unless set). Anything but a whole number above 0 stops ArtyCode at the start
with a message saying where to fix it. `/context` sets `context_tokens` for you with a slider (or `/context 16k`, `/context auto` to clear it), never above the window the model reports; `ARTY_CLI_CONTEXT_TOKENS` still wins when it is set. `notify` (or `ARTY_CLI_NOTIFY`) set to `off` stops the bell and desktop notice
of the terminal interface; they are on unless set. `auto_revert` (or `ARTY_CLI_AUTO_REVERT`) set to `off` stops ArtyCode putting back a request's edits when a check that passed before it fails after it (see [Built-in working rules](working-rules.md)); it is on unless set. `plan_model` and `build_model` (or `ARTY_CLI_PLAN_MODEL` and `ARTY_CLI_BUILD_MODEL`) name the model for the planning and the building phase (see [Plan, then a fresh build](usage.md#plan-then-a-fresh-build)); both are the usual model unless set. `update_notice` (or `ARTY_CLI_UPDATE_NOTICE`) set to `off` stops
the [check for a newer release](checking-and-updating.md) at the start of a chat; it is on unless set. `lintAfterEdits` and `diagnosticsAfterEdits` in `settings.json` (both on unless set to `false`)
control the [checks after edits](checks-and-sandbox.md); `goVetAfterEdits` (off unless set to `true` in your own
`settings.json`) adds `go vet`, run offline with the Go you installed. tsc runs only inside the sandbox.
`"learnRepos": false` in `settings.json` (your own, or a trusted project's `.arty/settings.json`; either one turns it
off) stops ArtyCode learning each repo: nothing is recorded, stated or dropped, and `/learned` says it is off. It is on
unless set. See [Learned facts](usage.md#learned-facts-about-each-repo).

When something goes wrong the message says what to do next. A refused key says to run `arty-cli login` again; a
model the brain doesn't have says so and points at `/model` (or `--model` for one run); neither suggests waiting.
A brain that can't be reached, or a connection that drops, names the address and asks you to try again once it's
back. For an `outside/` model the messages name that server by its short name and address instead: a refused key says to run
`arty-cli login outside`, a model it lacks points at `/model`, and a busy or rate-limited server asks you to try again in
a minute. `/model` marks a model the server lists as `"available": false` with "(offline)" (Arty's models too, when
Arty's brain says one is offline), and a chat with a model the server answers with 503 `model_unavailable` says the model
is offline right now instead of waiting and retrying.

## Which address gets the saved key

`arty-cli login` saves the address of your Arty brain (`base_url`, `remote_url`) with the key, and the saved key is sent
only to an address in the settings file. When `ARTY_URL` or `ARTY_REMOTE_URL` names another one, the saved key is not
sent there and ArtyCode says so: run `arty-cli login` to log in to that address, or set `ARTY_API_KEY` for it yourself. A
key in `ARTY_API_KEY` is your own choice and is always used. The saved Cloudflare Access secret goes only to the saved
`remote_url`; login asks before it is sent to a new one, and `ARTY_ACCESS_CLIENT_ID` with `ARTY_ACCESS_CLIENT_SECRET`
replace it. A project's `.arty/settings.json` can't set an address.

Over plain `http` a saved key is sent only to this computer or an address on your home network; login refuses any other
`http` address. An IPv6 address counts as home when it is private or in the same network (/64) as this computer. A name
that also leads to an address elsewhere is refused: use `https`, or the number of the server on your home network. Requests to such an address skip any proxy settings. The address on your network (`base_url`) must also prove it knows the key first, as before.

If you logged in before addresses were saved and yours is only in `ARTY_URL` or `ARTY_REMOTE_URL`, run `arty-cli login`
once more. With the address in the settings file nothing changes,
unless it is an `http` address that also leads outside your home network.

## A model server on this computer

`arty-cli login local` asks ports 1234, 1337, 5001, 8000, 8080 and 11434 on 127.0.0.1 for `/v1/models` (1.5 s each, at
once, no key and nothing else sent), lists every server that answers with its kind and models, and saves your pick as
a server named `local-<port>` with no key. Only a server on this computer (127.0.0.1, localhost or ::1) may be saved
without a key; requests to it carry no `Authorization` or `x-api-key` header (no key from the environment is ever sent
either), they skip any proxy settings, and for a Messages API server on this computer the SDK's custom-headers
environment variable is not applied (outside servers elsewhere keep it). A server that answers 401 or 403 is listed as
needing a key, to be added with `arty-cli login outside`. On a first run with nothing set up this search runs before
the login menu. With a local server saved and no Arty brain, the first of its models becomes the model, ArtyCode talks
to it as to any outside server, and the context window is read from its model list where it reports one (otherwise
12,288 tokens are assumed; `/context` sets it). ArtyCode does not download or start models.

## Remote servers

`arty-cli login outside` asks for a short name (letters, digits, `-` and `_`), an address and a key, works out whether
the server speaks the Messages API or is OpenAI-compatible, and saves it as one entry of `remote_servers` in the
settings file (name, url, key, protocol; the protocol is `messages` or `openai`). Run it again with an existing name to
update that server. A server saved without a protocol (by an older ArtyCode, or in the `outside_url` fields below) is
checked the same way the first time it is used, by a chat, `/model` or `arty doctor`, and the answer is written into
that server's entry in the settings file, which stays private; nothing else in the file changes and the key is never
shown. Only a clear answer is saved: a model list in the Messages API form saves `messages`, and a non-empty
OpenAI-style list saves `openai`. A server that is busy, failing or can't be reached is not taken for either: the message
says so and how to set the kind yourself (`"protocol"` in its `remote_servers` entry, or `"outside_protocol"` and
`ARTY_OUTSIDE_PROTOCOL` for the `outside_url` server), nothing is saved and it is checked again next time (at most once a
minute). A server that answers both checks but lists no models (a proxy that only serves `/chat/completions`, say) is
used as OpenAI-compatible for the session, as before, without saving anything. The checks behind the welcome line and
the context window wait at most 5 seconds; a chat waits the usual 30. If a saved kind is ever wrong, run
`arty-cli login outside` again with the same name to check and save it afresh. A server given only by environment
variables is checked the same way but nothing is written. When the kind was found but the settings file can't be
written, it is used for the session and a notice says so once. A request that carries a key (to an outside server, to
Arty's brain or its sign-in) follows a redirect only to the same address: one to another host, port or from `http` to `https` is
reported and not followed, so the key is never sent there; give the new address yourself if you trust it.
`arty-cli login outside list` shows the saved servers without their keys and
`arty-cli login outside remove <name>` removes one. Several servers can be saved at once and `/model` lists the models of
all of them as `outside/<name>/<model>`; a server that can't be reached shows as a line `outside/<name>: unreachable (<reason>)` that cannot be picked, without hiding the others.

A file written before servers had names, with `outside_url` and `outside_key` (and `ARTY_OUTSIDE_URL`,
`ARTY_OUTSIDE_KEY`, `ARTY_OUTSIDE_PROTOCOL`), keeps working as one server named `outside` whose models are listed as
`outside/<model>`. It is rewritten in the new form only when you add, update or remove a server. Its saved key and
protocol are used only for its saved address: an `ARTY_OUTSIDE_URL` with another address needs `ARTY_OUTSIDE_KEY` too,
unless that server is on this computer.

When a saved server in `remote_servers` is itself named `outside`, the `ARTY_OUTSIDE_*` variables win over it for that
process only: the settings file is not changed, and the other saved servers stay as they are. Each variable replaces its
own part, with one exception: an `ARTY_OUTSIDE_URL` that is not the saved address takes neither the saved key nor the
saved protocol, so a saved key is never sent to another address. Give `ARTY_OUTSIDE_KEY` with it, unless the server is on
this computer; without one ArtyCode stops with a message saying so. The model is not changed: name one that server has
with `--model` or `ARTY_CLI_MODEL`.

## What ArtyCode works out for each remote model

For every model on every server ArtyCode asks the server what it can do and uses it automatically: the context window
(used unless `context_tokens` is set, and explained by `/context`), the reply size (the model's output limit, never
above 64000), whether it thinks and at which effort levels, whether it takes images, and whether it takes tools. Tools
are left out for a model that can't take them and images are replaced by a short note for a model that can't see them.
Thinking shows through the same live thinking line as for any model. For now the effort level of a remote model comes
from the `thinking` level in its `model_overrides` entry (below), sent only where the server accepts an effort. When a server reports nothing, ArtyCode uses a 12288 token window, a 16000 token reply and no thinking
or effort fields. When a server answers that it doesn't know a field, ArtyCode remembers that for that model on that
server, leaves the field out from then on and repeats the request once (an answer listing several, such as a field
of one tool beside a request field like `thinking`, teaches each of them); when it answers that the conversation is longer
than a context window it states, ArtyCode remembers that window for the model and the usual summarising follows. `/model` shows a short line of features next to each model.

To set any of this yourself, add `model_overrides` to the settings file. Each entry is a model profile; it wins over what
the server reports and over what was learned:

```json
"model_overrides": [
  {"model": "outside/work/some-model", "context_tokens": 65536, "output_tokens": 8000, "thinking": "high"},
  {"model": "outside/work/qwen*", "temperature": 0.2, "thinking_tokens": 4000}
]
```

`model` is the model's name as `/model` shows it, or a pattern with `*`, `?` or `[...]`. A name containing any of those
characters is always read as a pattern, and patterns are case-sensitive. A trusted project can hold its own
`model_overrides` in `.arty/settings.json`; an untrusted project's are ignored. Several entries can match one model, and
each part is taken from the first entry that sets it, looking in this order: the project's entry named exactly, the
project's patterns (in the order listed), your entry named exactly, your patterns. So a broad pattern in the project
never hides a part you set for one model in your own settings. Every part is optional:

- `context_tokens` is the context window in tokens.
- `output_tokens` is the most the model may write in one reply.
- `thinking` is `on`, `off` or an effort level (`low`, `medium`, `high`, `xhigh`, `max`).
- `thinking_tokens` caps how much the model may think in one turn. When it thinks past the cap, or a reply is cut off by
  its length limit while it was still thinking, ArtyCode stops that turn, says so in one line and asks again once with
  thinking off (the `chat_template_kwargs` field; a server that refuses it is remembered and then only the reasoning
  effort is left out). It never loops: the second answer is taken as it comes. The next turn thinks as usual again.
  Reasoning that a model writes inside its normal text between `<think>` tags is not counted.
- `temperature` is a number from 0 to 2 sent with each request to a chat style server (a server that refuses the field is
  remembered and asked again without it). The Messages API connection leaves
  it out, because the SDK it uses takes no temperature.
- `tool_format` is `text` for a model that needs its tools written as text; ArtyCode sets it itself after a model keeps failing
  tool calls (see [Tools](tools.md#when-a-model-gets-a-tool-call-wrong)), and you can set it by hand or remove it.
- `code_mode` is `true` to offer the model `run_tools`, which runs a short script of several tool calls (see
  [Code Mode](usage.md#code-mode-several-tool-calls-in-one-script)), or `false` to keep it off. It is off unless set,
  and it is only read from your own settings: a project's `model_overrides` can't turn it on.

Where the context window comes from, strongest first: the profile, then what the model's server reports (for a chat style
server one of `context_length`, `context_window`, `max_context_length`, `max_model_len`, `max_context_tokens`,
`context_size` or `n_ctx`, at the top of the model's entry or inside its `meta`, where a `n_ctx` inside `meta` is
preferred because it is the size the server actually runs with; a `n_ctx_train` is only an upper limit and is never taken
as the window by itself; for a Messages API server the model's `max_input_tokens`), then the 12288 token default. When a
server answers that a request exceeds its available context size and says its `n_ctx`, ArtyCode learns that window for the
model and summarises the conversation as usual. The server is asked once and the answer is kept for the
session. `/context` and `arty doctor` both say which of these the number came from.

## Permission rules

Rules that allow, ask about or forbid tools and commands go under `permissions` in `settings.json` in the same config
folder (every project) or in a trusted project's `.arty/settings.json`, as an ordered list:

```json
"permissions": {
  "rules": [
    {"tool": "run_command", "match": "npm *", "do": "allow"},
    {"tool": "run_command", "match": "npm publish:*", "do": "ask"},
    {"tool": "write_file", "path": "secrets/*", "do": "deny"}
  ]
}
```

Deny always wins; otherwise the last matching rule decides, and in auto mode an ask rule refuses instead of asking. A
deny or ask rule that can't be read stops ArtyCode at the start with a message saying where to fix it, and a broken
allow rule is skipped. `/permissions` lists the rules in use. The full description is in
[Permission rules](permissions.md#permission-rules).

