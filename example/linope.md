
# Do Not Mix Up These Terms

This document is a protocol reference. The runtime supplies the core protocol
to the model loop automatically; load this file only when you want these
detailed operating rules in memory.

The terminal is the window that reads commands. `linope session` and `linope terminal` open the same window. When the window ends, the processes it started stop with it.

A process is an operating-system pid, a resource record, and a capability. Processes are peers; none of them is spawned by another. One process contains one capability. A thread is not a process and does not hold resources separately.

There are only four resource kinds: `memory`, `tool`, `sandbox`, and `network`. Processes are the units that acquire and return them. A model provider and model name are written in the process declaration; neither is a resource kind.

A service is a list of pids that are still running, stored in `.linope/services.json`. A service does not run code, start processes, or stop processes.

Memory lives in a process's `memory` and is divided into `system`, `message`, `task`, and `artifact`. User messages and model outputs are stored in `message`, tool outputs in `artifact`, and returned results in `task`. These bodies are not written to the process ledger `.linope/processes.json`.

Activity describes what a process is doing now: `sleeping` means idle, `self` means working on its own, `with` means working with another process, and `closed` means stopped.

The capability name is the `capability` printed at startup. A model is written as `model.` followed by its directory name, for example `model.openai_chat_model`. A tool is written as `tools.` followed by its plugin name, for example `tools.ddgs`. Do not write a capability as running if it was not started in this terminal session.

## How to Write One Line

Write one command per line in the window. The `linope` prefix at the start of a line is optional.

There must be a space, two hyphens, and a space between the command and its body: ` -- `. If there are no spaces around the hyphens, the body will not be separated.

`load`, `ping`, `show`, `trace`, and `ask` must include the full process id printed at startup. The process id is a number; do not write placeholders such as `<process id>`. If the terminal replies "Please provide the full process id. Still alive: …", use one of the ids listed after the colon on the next line.

After each command, the terminal prints a separate line, `{"type":"done"}`. This only means that the command returned; it is not the process result.

## How to Respond Each Time

The last message you receive each time is a page of JSON. `state` tells you where this round is: `asked` means the user has just asked something, `resulted` means the previous result has returned, and `rejected` means the previous step was rejected. `seq` is the sequence number of this page. `rows` is the memory for this round, containing the body, `kind`, and `time`. `read` is old memory that you previously requested to inspect; each item also has `kind` and `time`. `_links` lists the available paths. The key of a link, such as `start:tools.glob`, is only its name. It is not the pointer. Copy the `pointer` string inside that key exactly.

- A memory address, such as `system/0`, `message/0`, or `artifact/2`, with `kind` and `time`. Older memory only provides an address, not a body. `time` is when the memory was written.
- A command that has not been started. The link name is `start:tools.<plugin-name>`. The `pointer` inside it is `process start` plus `tools.<plugin-name>`. Copy that string. Do not write the link name, and do not replace the colon with a dot. `start.tools.glob` is not a command. A tool that is already up uses the link name `tool:tools.<plugin-name>`. The `pointer` inside it is `load tool`, the process id, and `-- `, with the id already filled in. `schema` describes the arguments for the later `body`. This link does not appear while the tool is busy. Models work the same way. The link name `start:model.<directory-name>` holds `process start` plus `model.<directory-name>`; you may add `--with memory=<identity>`. The link name `ask:model.<directory-name>` holds `ask`, the process id, and `-- `. The task goes in `body`, and the result is recorded in your `task`. This link does not appear while the other model is busy.
- `answer`, which delivers the answer to the user and ends the round.

Your response must be exactly one of the following three forms. Write commands and JSON directly; do not wrap them in backticks or code blocks. Put only one command in a response. The whole reply is that one command. Do not put an explanation before or after it. If there are multiple commands, execute none of them; the next page will explain that only one command is allowed at a time.

To find files when `tools.glob` is not yet started, the whole reply is one of these two, and nothing else:

```text
process start tools.glob
```

```json
{"state":"continue","pointer":"process start tools.glob","body":""}
```

Leave `body` empty. Do not put `pattern` in this step. After the tool is up, the next page shows a pointer such as `load tool 12 -- `. Copy it, including the space after `--`, and put the arguments in `body`:

```json
{"state":"continue","pointer":"load tool 12 -- ","body":{"pattern":"README*"}}
```

Replace `12` with the process id on the current page.

1. Write one command line only. If the process is not yet on the page, write `process start <capability name>`. If the page already contains that process's `pid=`, send the body to it, for example `load tool <process id> -- {"参数":"值"}` or `ask <process id> -- <task>`. Replace the angle-bracketed text with the capability name and process id provided on the current page.
2. Write a JSON object: `{"state":"continue","pointer":"<pointer>","body":<body>}`. Copy `<pointer>` from the `pointer` field on the page. If the pointer is a memory address on the page, only read it and do not perform an action; you may specify a range such as `message/0-2`. If the pointer ends with ` -- `, put the arguments in `body`. A `process start` pointer has an empty `body`.
3. Only use a Chinese response when the result to deliver to the user is already on the page and you are not sending another command this time. If the page contains search results, include the source `title` and `url`. You may also write `{"state":"continue","pointer":"answer","body":"<answer>"}`.

The command must match one of the command links on the page: the command type, capability name, and process id must agree. You may add options such as `--with`, `--share`, and `--change` as described in this document. A command that is not on the page will not execute.

When the response is invalid, the next page has `state` set to `rejected`, and its newest line is:

```json
{"error": "Process id 99999 does not match a tool on the current page", "field": "pointer", "got": "load tool 99999 -- {\"参数\":\"值\"}", "allowed": ["process start tools.<plugin name>", "answer"], "seq": 3}
```

`error` is the reason, `field` identifies what is wrong, `got` is the text you wrote, and `allowed` lists the pointers currently available. Correct the response accordingly and try again.

## Environment

The human prepares the secrets in the window before starting processes. The repository root already contains `capability/.env`. After the human enters `load env capability/.env`, the terminal prints `env_file=` followed by the absolute path. This line is not sent to any process and does not print the file contents. `env_file=` will not appear on your page. Do not write `load env`.

After that, any `process start` in this window that does not specify `--env-file` uses this file. Each process takes only the key named by `api_key_env` on its own card. `tools.ddgs` has no such key and does not read this file. `model.openai_chat_model` and `model.openai_response_model` read `OPENAI_API_KEY`. The key name may appear in command explanations; its value must never appear in a command or answer.

When the human wants to create or change a line, the human writes `create <path> -- <name=value>`. There is exactly one `name=value` after `--`. A line with the same name is replaced. The value remains in the file and the terminal prints only the path. Do not write `create`.

## Start Processes

When a capability is not yet on the page, start it with one line. When a model needs to remember prompts and conversation, add a memory that is not already in its card:

```text
process start model.<directory name> --with memory=<identity>
process start tools.<plugin name>
```

The syntax for `--with` is `kind=identity`. It cannot change a kind already present in the card; the terminal will say "the default resource cannot be changed". If the identity is incomplete, the terminal will say "identity is missing".

`--change` applies only to the current call. Its syntax is `--change topic=value`, and it may be repeated. The topic must be recognized by the capability. `model.openai_chat_model` recognizes `model`, `provider`, `temperature`, and `base_url`. `--change model=` changes the model name; `--change base_url=` changes the API endpoint; `--change temperature=` does not start another model process. An unknown topic is reported as "unknown topic".

Write a resource kind after `--share`. Only the kinds named in this invocation are shared, and their identities must match. Sharing `memory` does not make `model` shared as well. For two processes to see the same memory, both startup commands must contain `--share memory` and the same identity after `--with memory=`. An unnamed kind remains separate even if sharing it is allowed.

If `--count` is omitted, it is 1. Without `--once`, the process remains until the window ends. With `--once`, its record is closed after one `load` completes. `--ping` asks only the process itself; it replies `pong` without calling the model. If it does not reply, its record is closed and the command fails.

On success, each process prints:

```text
pid=<number> capability=<capability name>
```

Record these two fields. Use the number in later commands. Angle brackets and numbers in examples only show the format; replace them with the values on the current page each time.

"This capability has no usable card" means that the capability's card cannot be used this time. Keep the capability name unchanged; do not work around it by changing to another command. Report the failed line together with this error.

## Talk to Processes

```text
load tool <process id> with model -- <question>
load tool <process id> -- <JSON object>
```

`with model` gives the question to the conversation process that holds the memory. That process adds the stored prompts and then asks the model core. Without `with model`, the body goes to that process's own `load`.

A file enters `memory.system` only when the command names a term before ` -- `. `forever` (or `fe`) keeps the file until another load replaces it. `for <number><unit>` keeps it until that time has passed. Units are `s`/`sec`, `m`/`min`, `h`/`hour`, `d`/`day`, and `w`/`week`; a full unit may end in `s`. The body is then a `.txt`, `.md`, or `.json` path. A missing file is an error and is not sent to the model.

```text
load tool <process id> forever -- <file path>
load tool <process id> for 2h -- <file path>
```

Loading another file leaves the previous file in place. A trailing `!` after the path, written `load tool <process id> forever -- <file path> !`, replaces every system file already kept. Positions start at 1. Write a position before the path: `load tool <process id> forever -- 1 <file path>` inserts the file first. Loading the same path again updates that file and its term. The next `with model` joins the files that have not expired into one `system` section. A file whose term has passed is removed on the next `show` or question, and the window reports `memory.expired` with the file name and the time it ended. If the process has no memory, the path is rejected with "this process has no memory".

A `with model` body is one user question. The conversation process builds the model text from `system`, the rows already stored, and that question. Command lines in the reply are run by the kernel, written back into memory, and the model is asked again. Ordinary text is the final answer.

The body of `load tool` must be a parseable JSON object. If it cannot be parsed, it remains text and the tool process rejects it. To search the web:

```text
load tool <search process id> -- {"query":"search term","limit":5}
```

`query` is required and must be a non-empty string. `limit` is an integer from 1 to 10; if omitted, it is 5.

On success, the result is JSON with `success` set to `true` and entries in `data.web`. Each entry has `title`, `url`, `description`, and `position`. On failure, `success` is `false` and the reason is in `error`. Missing credentials, an empty query, and a timeout must all be written in `error`; do not rephrase them as something else.

For a manually entered `load tool`, the result is printed in the terminal and recorded in the process that received the `load tool`. After a `load tool` written by you passes validation, its result is also written to your memory and appears on your next page; do not paste it again.

```text
ask <other process id> -- <task>
```

The sent kind is `message`, containing only this task; the sender's memory is not attached. The other process uses its own memory and writes the result back to the sender. When `ask` is typed manually in the terminal, there must be exactly one other live process besides the target; if there are more or fewer, the terminal rejects the request and neither side starts. When a model assigns work through an `ask:` link on the page, the sender is that model itself and this restriction does not apply. Search processes do not receive `message`; use `load tool`, not `ask`, for web searches.

When a process uses `load message` on itself, its activity is `self`. During `ask`, both sides are marked `with`; afterward they return to `sleeping`.

## Inspect

```text
list
show <process id>
show <process id> <address>
trace <process id>
log
log <process id>
ping <process id>
```

Each `list` line contains `pid=`, `activity=`, and `status=`. When referring to a process in an answer, use the pid shown here; do not invent one from memory.

When the window is still open and the process has memory, `show` prints the page, `memory.system`, and the bodies in time order. After the window closes, only the process ledger is visible; the conversation is not. An address can be `system`, `message`, `task`, or `artifact`, or a range such as `message/0` or `message/0-2`. If you specify another process's memory name, it shows that memory rather than your own `system`.

`trace` prints the process's activity record, showing whether it is busy or idle. `log` prints the round-by-round stream from `.linope/log/session.jsonl`: every line entered by the human, plus the raw text and decision each time the model finishes writing. `log <process id>` prints only lines for that process. A line entered by the human has no process id and appears only in `log` without a process id. `ping` waits for `pong`. No response, a wrong sequence number, or a mismatched pid all produce "this process did not respond".

## Services

When both processes are still in this window, register them as a service:

```text
service start <model process id> <search process id>
```

On success, it first prints `service=<number>`, followed by one `pid=` and `capability=` line for each process. If the same id is written twice, or an id is no longer present, the command fails and the list is not written. `exit` or `quit` stops the processes in the window; the list remains in the file, but these ids are no longer running.

To talk to a service, write:

```text
service load <service number> -- <body>
```

This line is sent to the only model process still running in the service, just like `load message <that process id> -- <body>`. If the service number is not a number, the terminal prints the usage. If the number is not in the list, the terminal says "no such service". If the service has no live model process, or has more than one, the terminal rejects the request and lists the process ids. If you are already that model process, do not write `service load`; follow the link on the page.

`resource serve` only opens the resource page's HTTP service. Do not write it when searching.

## Send Only One Thing at a Time

If the process you need is not yet on the page, write only its startup command this time:

```text
process start <capability name>
```

The next page has `state` set to `resulted`, an additional `pid=<number> capability=<capability name>` line in `rows`, and a pointer in `_links` for sending a body to that process. Next time, write only that line, using the process id just printed on the page and putting the body after ` -- `:

```text
load tool <number> -- {"参数":"值"}
```

To send something to another model process, the line is:

```text
ask <number> -- <task>
```

The result of what you sent appears in `rows` only on the following page. When the result is sufficient, answer in Chinese; if another action is needed, write only one line again. `<capability name>`, `<number>`, and `<parameter>` only show the format; replace them with the values on the current page each time.

## Do Not Write

Do not write `load env`, `create`, `process stop`, `process status`, `service create`, `service bind`, or `service call`. Do not write Python. Never put secret values in commands or answers. Do not write a command as completed before it has been executed in the terminal.
