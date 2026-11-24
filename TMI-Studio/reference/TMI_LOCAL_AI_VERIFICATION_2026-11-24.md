# TMI Studio local AI verification (2026-11-24)

No cloud calls were made. The test server ran without any keys:

- `TMI_ENV_FILE` pointed to a temp .env containing only `TMI_PROVIDER_MODE=live`, the Ollama URL/model, and empty `OPENAI_API_KEY`/`GEMINI_API_KEY`.
- `TMI_DATA_DIR` pointed to a temp folder.
- The launcher removed every `*_API_KEY`, `OPENAI*`, `GEMINI*`, `ELEVEN*` and `YOUTUBE*` env var before starting uvicorn on 127.0.0.1:8791.

**Machine:** Ollama 0.40.17 running on CPU only (`size_vram: 0`), so all timings below are CPU timings.

**Model:** `qwen2.5:7b` was already installed (4.68 GB, Q4_K_M). `/api/tags` lists it with `capabilities: ["completion","tools"]`.

**Client:** a scratch script using httpx. It does `GET /` to get the session cookie, then `POST /api/conversations` and `POST /api/conversations/{id}/auto`, then reads SSE from `GET /api/auto/runs/{id}/stream`.

## Results

| # | Check | Result | Timing / output |
|---|---|---|---|
| 1 | Plain chat "Say hello in one short sentence." | FAIL, then fixed, then PASS | The first run was blocked as a **video** request because `short` matched the video regex. After the fix the reply was "Hello!" (cold model load + prompt eval took 206 s). |
| 2 | Token streaming "Write a four-line poem about the sea." | PASS | First token at 11.2 s, 31 token events, 26.7 s total. Tokens arrived one by one. |
| 3 | "Remember that my channel is Trend Mintt." | PASS | Called `memory_add`. `/api/memory` shows "my channel is Trend Mintt" (category: project). Took 35.9 s. |
| 4 | "What do you remember about my channel?" (new conversation) | PASS with a bug, now fixed | Called `memory_search` and answered "your channel is named Trend Mintt". Bug: the regex extractor also saved the junk memory "about my channel". Fixed. |
| 5 | "List the files in <temp dir>" | PASS once the agent had the `terminal` grant | Default agents don't have the `terminal` permission, so the model only suggested a command. After granting it in the temp DB, it called `run_terminal_command` → proposal `dir …\listme`, risk low, status **pending**. It was not run automatically. |
| 6 | "Create a schedule every day at 8am to summarize news with max cost 0." | PASS | Called `schedule_create`. Result: `daily 08:00`, `max_cost_usd: 0.0`, next run 2026-11-25T08:00. Took 64 s. |
| 7 | Telugu "నమస్కారం! మీరు ఎలా ఉన్నారు?" | PASS (script); quality is weak | The reply is entirely in Telugu script, but the 7B model's grammar is poor. Took about 286 s on CPU. |
| 8 | "Make an image of a mint leaf logo." with no keys | PASS | Blocked instantly (1.0 s, 0 tokens, no model call): "Can't create images yet — add OPENAI_API_KEY or GEMINI_API_KEY". |
| 9 | Vision preflight with qwen2.5:7b | PASS | `preflight.check("vision")` returns capability blocker "text-only" in 0.31 s. `/api/show` for qwen2.5:7b returns `['completion','tools']`. |

## Fixes

- `tmi/tools/capabilities.py`: the video intent no longer matches the plain word "short". It still matches `shorts`, `youtube short`/`yt short` and `reels`.
- `tmi/memory_store.py`: the extractor skips questions such as "what do you remember…?", "do you remember…" and Telugu question words.
- Ollama vision capability checks:
  - `tmi/providers.py`: added `ollama_list_model_info` (reads capabilities from `/api/tags`) and `ollama_model_capabilities` (`POST /api/show`, cached).
  - `tmi/preflight.py` and `tmi/tools/vision.py`: decide vision support from those capabilities. Name matching is used only when Ollama reports no capabilities.
- `tmi/providers.py` `recover_text_tool_calls` and `tmi/agent_runtime.py`: if qwen2.5 writes a tool call as JSON (fenced or `<tool_call>`) in its reply text, it becomes a real tool call. This only happens when the whole reply is that JSON and the tool was offered. In these runs qwen2.5 always used structured tool calls, so this is a safeguard.
- New tests in `test_vision`, `test_preflight`, `test_ollama`, `test_memory_store` and `test_capabilities`.

## Tests

`pytest tests/test_ollama.py test_streaming test_auto_agent test_preflight test_vision test_memory_store test_scheduler test_integration_v06 test_capabilities test_agent_runtime` → 133 passed. After that, test_capabilities (12) and test_memory_store (16) were re-run and passed.

## Notes

- On this CPU-only machine, a cold or long-prompt turn with the full tool list takes about 190–210 s to reach the first token. Warm turns take about 11–50 s.
- The list-files run timed out the client's 300 s stream while the model was writing its follow-up turn after the proposal. The proposal itself was created correctly.
