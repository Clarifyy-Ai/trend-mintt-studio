# Adding an integration

The registry is `REGISTRY` in `tmi/connections.py`. Each row has an id, the settings keys it needs, the agent tool names it exposes, and a status of `working` or `limited`.

To add a service:

1. Add its secret name to `KEY_NAMES` in `tmi/config.py` if the value must stay in the OS vault.
2. Add an `Integration` row.
3. Add a branch in `test_integration` that calls the service with the injected HTTP transport and never returns the key.
4. Add an agent tool in `_desk_tools` in `tmi/auto_agent.py`. Paid or outbound calls should return a `__pause__` confirm or spend card.
5. Cover the test with a fake transport. Do not put a real key in the test or the repo.

Shipped rows:

| Id | What works in this build | What does not |
| --- | --- | --- |
| openai | Short test completion, then the existing tool-calling agent uses that model | No new OpenAI product surface beyond chat and the tools already in the app |
| gemini | Same, through generateContent | Same limit |
| elevenlabs | List voices, list Conversational AI agents, request a signed `wss://` URL. Speech still uses the existing spend gate | This app does not open the microphone WebSocket itself |
| supabase | Optional JSON sync of `app_records`. SQLite remains the database that works offline. SQL and RLS notes are in `supabase/` | Episode tables and media are not stored in Supabase |
| rest | Save an HTTPS base URL and call `GET` or `POST` on a path after you approve it | No OpenAPI import. You type the path. |
