# moac

Models, options, accounts, capabilities: the one place an AI call is configured and made. Every tool here goes through it (`dienpy`'s hunks and feed, `cril`, `deckard` over the CLI). It imports nothing from `dienpy`, which imports it; shared helpers come from [`dienraw`](../dienraw/README.md). No personal paths or machine-specific config.

## Layout

```
moac/        Python package; each public module is a CLI command (protocli Dispatcher.from_package), helpers are underscore-prefixed
tests/       synthetic fixtures only
```

`uv run moac ...`, `uv run pytest`. Installed with `make install-moac` from the repo root.

## Start here

`moac profiles` is the one look that says what AI this machine can call: every profile with its backend and model, the tool keys bound to it, what serves it and whether that is up, and under the table the config file (the repo file its link points at) and the ledger. `moac ledger` then says what has been called: per tool key, profile and model the calls, the failed ones, median and tail seconds and tokens (`--last N` for the newest calls, `--tool` and `--profile` to narrow). A session told to use moac needs nothing else to find its way.

## Serving and the ledger

- A profile may name what serves it: `serve = "<unit>"`, a systemd user unit (a llama-server on this machine, a tunnel to one on another). `moac up <profile>` starts it and waits until the endpoint answers, printing what it reports (`_serve.reports`: context size and whether it takes images, or for a speech server the model it loaded); `moac down <profile>` stops it and frees its memory; `moac check` says `down: moac up <profile>` instead of a bare connection error. `moac.serving(profile)` does the same for the length of a `with` block, for a command whose use is the model's: the block waits until the endpoint answers; a unit that was down is started, and stopped when the last block using it ends, however it ends (each block holds `<unit>.lock` in `_serve.RUNTIME` shared, and `<unit>.started` there says a block started it); one `moac up` started, or took over during a block, is left up. Nothing else starts a unit: a model that fills a GPU must not come up under a game or another model unasked.
- Every captured call (`send`, so `moac ask` and every Python caller) appends one line to the ledger (`_ledger.PATH`: `MOAC_LEDGER`, else under `~/.local/state/moac/`): when, the tool key and profile `resolve` built the backend for (`Backend.tool`, `Backend.profile`, which do not take part in a backend's equality), the backend kind, the model that answered, tokens, usd, seconds, whether a schema was asked, how many images went with it, the caller's directory, and the error when it failed. Never the prompt or the reply. `moac._testing.no_host_config` gives tests a ledger of their own.
- Images: `Need(images=True)` and `send(..., images=[paths])`, `moac ask --image FILE` (repeatable). An openai endpoint gets them inline as content parts. On cli the prompt goes in as one stream-json user message (`--input-format stream-json`) whose image blocks precede its text, and the reply is read from the stream's `result` event, which carries what `--output-format json` does: no tool and no extra turn, so an isolated call still sees only its prompt and its pictures. `resolve` refuses the need on api, where it is not implemented.

## Accounts

An account is one claude config directory, so several logins stay signed in side by side. They live in `~/.config/moac/moac.toml`; with no `[account]` table there is one implicit account: the claude command's own default location, or wherever an inherited `CLAUDE_CONFIG_DIR` points.

```toml
default_account = "work"

[account.work]

[account.personal]
config_dir = "/path/to/.claude-personal"
```

- The account a call runs on: `--account`, then `MOAC_ACCOUNT`, then `default_account`, then the first account declared. `Need(account=...)` is the same choice from Python; a backend without accounts refuses it. A session exports `MOAC_ACCOUNT`, so what it starts stays on the same login.
- `--account any` (`_account.ANY`) lets a captured call (`send`) take whichever account has usage left, walking `_account.order()`: `default_account` first, then the others as declared. A call a usage limit stops (`usage.LIMIT_HINT` on its failure) marks its account for that model in `_account.LIMITS` until the latest full window that applies to the model resets (`usage.applies`), else (no window reads full, or the usage cannot be read) for `_transport._RECHECK`, and the next account takes it; a marked account is skipped for that model without a try until then, while other models still try it. Each attempt has its ledger row. A session runs on one account, so `launch` refuses `any`.
- A declared account without `config_dir` leaves `CLAUDE_CONFIG_DIR` unset, because naming the default location through that variable moves claude's global state file into the directory.
- `moac login <account>` creates the directory, symlinks what every account shares from the default one (`_account._SHARED`), and runs `claude auth login` there. Everything else, memory and history included, is the account's own.
- `moac who` lists the accounts with email, plan, login expiry and directory.
- `moac usage [--watch] [--account NAME]` shows the usage windows of every signed-in account, or the named one. `usage.windows()` reads the current account.

## Backends

A backend is a tagged union of kinds, because backends differ in capability, not just in fields:

| kind | transport | auth | schema output | repo tools | thinking effort |
| --- | --- | --- | --- | --- | --- |
| `openai` | HTTP chat-completions (llama-server, vLLM, an SSH-tunneled remote) | none | `response_format` json_schema | no | no |
| `api` | anthropic / google SDK by model prefix | `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` | not yet | no | `output_config.effort` under adaptive thinking (anthropic), thinking budget (gemini) |
| `speech` | HTTP audio transcriptions (`/v1/audio/transcriptions`: a whisper server, a tunneled remote) | none | no | no | no |
| `cli` | `claude` subprocess: `send` captures a `-p --output-format json` call, `launch` runs a session with inherited stdio | `login` (the claude command's own claude.ai credentials; the subprocess drops `ANTHROPIC_*` vars) or `env` | `--json-schema` | `--tools` | `--effort` |

A `speech` profile turns audio into text and does nothing else: `Need(audio=True)` resolves only to one, and any other need refuses it. `moac.transcribe(backend, audio, *, language, prompt, diarize, speakers)` is its captured call: the file's bytes go up as multipart with `response_format=verbose_json`, and a `Transcript` comes back with the `segments` (start, end and text, in seconds from the start of the audio sent), the language and the `Usage`; its ledger row adds `audio_seconds`, and `send` refuses a speech backend. `diarize` asks for OpenAI's `diarized_json` instead, where each segment also carries its `speaker`; `speakers` pairs names with clip files of those voices, sent as `known_speaker_names[]` and `known_speaker_references[]` (data URLs), so a voice that matches one comes back by name and any other by a letter. diencephalon's `whisper-server` (`dotfiles/.local/bin`, a uv script) is such an endpoint over faster-whisper, with Silero VAD in front so silence comes back as no segments, batched decoding for long audio, and a pyannote pipeline (`--diarization`) for `diarized_json`, which matches the named clips to the voices it finds by their embeddings.

Effort is one open vocabulary (`low|medium|high|xhigh|max`, empty = backend default), interpreted per kind: anthropic api sends it as `output_config.effort` under adaptive thinking, gemini api maps it to a thinking budget, cli passes it to `claude --effort`, openai refuses it. It comes from the caller's `Need` or the profile's `effort` field, and completion is advisory — an invalid value is refused at resolution with the valid set.

Callers declare a `Need(schema, tools, effort, timeout, account, isolated, images, audio)` and call `moac.resolve(tool, need, profile=...)`; resolution is capability-checked and refuses loudly before any tokens are spent or state is written. `moac.send(backend, system, user, *, schema=..., cwd=...)` is the captured call. It returns a `Reply`: `value` is the parsed object under a schema, else the reply text; `usage` is a `Usage` with the model id that answered, input, output, cache-read and cache-write tokens, `usd` (the CLI's notional cost on a subscription login, `None` where nothing prices the call) and seconds. `Need(isolated=True)` asks for a call that sees only its prompt. On cli it adds `--safe-mode --no-session-persistence` (no CLAUDE.md, memory, skills, MCP servers or saved session), passes `system` as `--system-prompt` in place of Claude Code's own prompt, and runs in an empty temporary directory unless `cwd` is given. The CLI still attaches what no flag removes: the signed-in account's email, today's date, the working directory and a few lines of its own harness text. openai and api calls carry nothing beyond the prompt. `moac.launch(cli_backend, prompt, *, interactive, safe, system, resume, log, cwd)` is the session shape for cli backends: interactive inherits the terminal and opens with the prompt, if any, as claude's positional prompt, its first message; non-interactive runs `-p` with the prompt on stdin, `--permission-mode auto` unless the profile sets one, and the backend's timeout; with `log` it streams `stream-json` there, prints one progress line per turn, and returns an `Outcome(session_id, result, subtype, is_error, returncode, turns)`. Both build argv from `cli_argv`, so model/effort/permission flags exist in one place. Every child process (`send`, `launch`, feed's shell jobs) runs under `moac.supervise`: the child leads its own process group, a timeout kills the whole group (outcome `subtype == moac.TIMEOUT`), SIGTERM/SIGHUP/Ctrl-C on the launcher take the child down first, and pipes decode with replacement. An interactive session is the exception — it stays in the terminal's foreground group so it owns the tty.

Timeout precedence: an explicit `--timeout` beats the profile's `timeout`, which beats the caller's `Need.timeout` (`moac.run.backend` layers them; the unattended default is `run._UNATTENDED_TIMEOUT`).

Profiles live in `~/.config/moac/moac.toml` layered over `_profiles.BUILTIN`, which is the one model table in the ecosystem: the tier ids (`HAIKU`, `SONNET`, `OPUS`, `FABLE` — exact, pinned) and the shortcut profiles over them (`soh|som`, `opuh|opux|opum`, `fabx`: tier + effort). A new model version is a one-line bump there; the shell aliases (`clopux`, `pipecl`, …) name profiles and carry no ids. A missing toml is a working config; `default` names the fallback profile, `[tool]` binds tool keys (`hunks`, `commit`, `run`, `feed`) to profiles, a cli profile may set `permission_mode`, and an unknown profile name resolves as a bare claude CLI model so ad-hoc model ids keep working.

```toml
default = "sonnet"

[profile.tunnel]
kind = "openai"
url = "http://localhost:8081/v1/chat/completions"

[profile.deep]
kind = "cli"
model = "opus"
effort = "xhigh"

[tool]
hunks = "fable"
commit = "tunnel"
```

- `moac profiles` — list profiles: kind, config, default marker, tool bindings.
- `moac check [profile]` — smoke test: endpoint reachable, key present, claude installed and logged in.
- `moac models [--provider P] [--refresh]` — the model-id cache (`~/.config/moac/models.json`, one list per API provider): lists it, re-fetching any provider's list older than `_cache.TTL` (`--refresh`: now). `moac.models.Target` completes `moac run`'s first argument from the profile names plus the cached anthropic ids — a read of the file, never a fetch, so tab stays instant; the feed scheduler calls `models.update(quiet=True)` at every cycle start, which keeps the cache fresh on a machine that runs it.
- `moac ask [profile] [file] [--tool KEY] [--raw TEXT] [--system TEXT] [--schema JSON|FILE] [--tools T,…] [--effort E] [--timeout S] [--cwd DIR] [--envelope] [--account NAME]` — the captured call (`moac.send`) as a command, for callers outside Python: the prompt from `--raw`, the file or stdin; the profile from the `[tool]` binding of `--tool` (default `ask`), then `default`, so each caller names its own key and each machine binds it; `--schema` returns one JSON object; `--image FILE` (repeatable) sends a picture with the prompt to an openai or cli profile; `--envelope` prints the profile, backend kind, effort and the call's `Usage` fields beside the reply, for callers that index their tools by speed or cost. The module is `ask`, not `send`, because `moac.send` is the library function.
- `moac run [profile] [file] [--interactive] [--safe] [--raw TEXT] [--auto] [--unattended] [--commit] [--timeout S] [--account NAME]` — the launcher behind every shell shortcut: a prompt from `--raw`, the file (frontmatter stripped, `_prompt_file`), or piped stdin runs non-interactively (auto permissions) and prints the reply; the profile defaults to the `[tool] run` binding, then `default`; `--interactive` opens a session instead, the prompt (from any of the three) as its first message; `--unattended` appends the queue rules (`moac.run.unattended_suffix`: no questions, take the recommended default, never commit, final report) and `--commit` lifts their never-commit rule. A failed run prints its synthesized result (`timed out after …`, `claude exited before reading the prompt`) to stderr and exits non-zero. `pipecl`/`pipeclf` and `cl*` are aliases onto it.
- `moac tmux FILE... [--session NAME] [--account NAME] [--auto]` — parallel briefs: one detached tmux session (`--session`, else the name of the files' common parent directory, under `tmux.PREFIX`) with a window per prompt file, each running `moac run <profile> <file> --interactive` in its own directory, so the file's body is that session's first message. The frontmatter sets the window: `name` (default the file stem), `cwd` (`~` and env vars expanded, default the current directory, refused when missing) and `profile` (default what `moac run` picks); `--account` (else the caller's `MOAC_ACCOUNT`) and `--auto` pass through to every window. It refuses a session that already exists, then prints the `moac attach` line that gets there. The windows run the interpreter that launched them (`tmux.MOAC`), so they use the same install.
- `moac attach [SESSION]` — switch to (inside tmux) or attach to a session `moac tmux` opened, named without `tmux.PREFIX`; TAB completes the live ones (`tmux.sessions`), and with no SESSION it takes the only live one.
