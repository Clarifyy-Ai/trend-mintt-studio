# Privacy — Trend Mintt Studio

Draft for review before public release.

## What stays on your computer

- **Projects, chats, media, logs** live in `%LOCALAPPDATA%\TrendMinttStudio\data`.
- **API keys** you add (in chat or in Settings) are written only to
  `%LOCALAPPDATA%\TrendMinttStudio\.env`. A key typed into the chat's key card is
  never stored in chat history, never written to logs, and never sent to an AI model.
- **Crash logs** (`data\logs\crash.log`, `startup_error.log`) stay local and have known
  secret patterns masked. Nothing is uploaded automatically.
- The app has no analytics or telemetry and no account with us.

## What leaves your computer, and only when you allow it

The app contacts a third-party service only when you have added that service's key
and the request is within your approved budget. Paid calls pause for your approval first.
What is sent is the content of that request, for example a chat message, a script, a
search query, or an image prompt:

| Service | Used for |
|---|---|
| OpenAI, Gemini | chat assistant, scripts, images, vision |
| ElevenLabs | narration |
| Tavily, Serper | web research |
| Kling, Runway | video generation |
| YouTube | uploads you start |
| Ollama (local) | offline chat, which stays on your machine |

Each provider handles that data under its own privacy policy and terms. You are
responsible for having the right to send the content you give them.

## Deleting your data

Uninstall the app, then delete `%LOCALAPPDATA%\TrendMinttStudio`. To revoke a key,
remove it from Settings and rotate it in the provider's dashboard.
