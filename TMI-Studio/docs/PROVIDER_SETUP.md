# Connect accounts in TMI Studio

Open **Manage connections** in the left sidebar. Enter keys in the named cards and click **Save .env**. In the packaged Windows app, the file is stored at `%LOCALAPPDATA%\TrendMinttStudio\.env`; the interface masks keys after saving. Do not paste keys into chat.

1. **OpenAI / ChatGPT:** enter `OPENAI_API_KEY` and the model ID you can use in `TMI_OPENAI_MODEL`.
2. **Google Gemini:** enter `GEMINI_API_KEY` and `TMI_GEMINI_MODEL`.
3. **ElevenLabs:** enter `ELEVENLABS_API_KEY`. The owner voice is `RoLT1qx7XJRXxWSIG5hS` (Bharadwaj); the configured model is `eleven_v4`. Keep those values unless the owner changes them.
4. **Research and media:** Tavily or Serper for search; the image and video provider fields are shown separately. Their keys alone do not make the end-to-end generation workflow available.

Saving automatically checks configured OpenAI, Gemini, and ElevenLabs connections. **Connect and choose model** saves the current field values before a repeat check. After a successful check, the app offers models returned by that account and saves the selected model. These checks read model and voice metadata and do not generate content. A configured key is not called connected until the check succeeds. Select **live** mode only when you intend to use a provider, then save. Live chat shows one capped cost confirmation before the model request; it does not require copying an approval ID.

The GUI's **Scene editor** loads an episode's `production_manifest.json`, previews imported stills, and allows clip order and duration edits. **Save draft** writes `timeline_draft.json`. This draft is separate from the approved render manifest; it does not silently alter a render. Full timeline overlay rendering and automatic asset generation are not yet complete.

The supplied reference files `short6_shadow_and_planes.mp4` and `TrendMintt_Ayyappa_Episode1_v4.mp4` are both vertical, 1080×1920, 30 fps H.264/AAC Shorts of 57.6 and 52.1 seconds respectively. They are visual and audio quality references, not proof that this app has already generated matching outputs.
