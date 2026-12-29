# SpaceXSI AI feature audit

The feature comparison was made December 14, 2026 against Home Assistant Core 2026.12.2. The [stable](https://version.home-assistant.io/stable.json) and [beta](https://version.home-assistant.io/beta.json) channels both reported that version. The baseline is [SpaceXSI 1.0.0](https://github.com/jeffglousher/spacexsi-home-assistant/releases/tag/1.0.0). Candidate features below require an updated installation.

## What Home Assistant can use

The comparison covers [Home Assistant AI](https://www.home-assistant.io/docs/ai/) and its [AI Task interfaces](https://www.home-assistant.io/integrations/ai_task/). Individual model, account and region limits still apply. The reference columns describe the Core integrations for [OpenAI](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/openai_conversation), [Google](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/google_generative_ai_conversation) and [Anthropic](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/anthropic).

| Home Assistant capability | OpenAI | Google | Anthropic | SpaceXSI 1.0.0 | 1.1.0 candidate |
| --- | --- | --- | --- | --- | --- |
| Assist, streamed replies and exposed device control | Yes | Yes | Yes | Yes | Preserved |
| Generate data and structured fields | Yes | Yes | Yes | Yes | Rejects missing fields, invalid choices, duplicate keys and nonfinite values |
| Attachments | Yes | Yes | Yes | JPEG, PNG, PDF for analysis | Adds WebP and ICO for analysis |
| Generate images | Yes | Yes | No | Generation and editing | Adds aspect ratio, 1k or 2k generation and WebP editing |
| Evaluate for Decisions | Dedicated API | No | No | Experimental opt-in on reconfiguration | Also available when adding a task, still off by default |

SpaceXSI implements all four [Core AI Task feature flags](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/components/ai_task/const.py). That does not guarantee equivalent results. In particular, Grok estimates probabilities through structured output. Treat them as estimates, measure them against known examples and keep consequential actions under human review. Automatic use of Decisions requires a separate Home Assistant permission.

## How to use the features

- **Suggest** uses the default data task. Choose SpaceXSI under Settings → System → AI and try it on a test automation, script or scene. Image generation and Decisions each have their own default. See [automation examples](automations.md).
- **Tool access** is configured per conversation agent. Use exposed device control for shared Assist. Reserve Home Assistant administration for a separate agent and an administrator session. MCP tools and Grok web search, X search and code execution are optional. See [configuration](configure.md).
- **Media** uses the standard image action for generation and editing. Up to five reference images share a 20 MiB limit. Resolution applies only to new images. Video generation and temporary sharing use separate administrator actions. Check [Grok image generation](https://docs.grok.com/developers/model-capabilities/images/generation) and [image understanding](https://docs.grok.com/developers/model-capabilities/images/understanding) against the selected subscription model before relying on a format.
- **Spoken Assist on released Core** uses separate speech recognition and synthesis providers. Grok supports both, including streaming synthesis. Home Assistant Labs [voice support](https://www.home-assistant.io/integrations/voice_support/) handles wake-word validation independently.

## Preview and remaining gaps

The candidate detects the development [conversation audio API](https://github.com/home-assistant/core/blob/2b6cc9fdd9dc58d43d5d9e7724902992df892226/homeassistant/components/conversation/models.py) and Assist voice detector. When both are available, select a direct voice and leave both speech providers unset in the [agent pipeline](https://github.com/home-assistant/core/blob/2b6cc9fdd9dc58d43d5d9e7724902992df892226/homeassistant/components/assist_pipeline/agent_pipeline.py). This preview transcribes one utterance, runs the normal tool-enabled conversation, then synthesizes the final answer. It has no simultaneous listening and speaking or mid-answer interruption. Use separate streaming TTS for earlier playback.

## 1.1.0 validation on December 29, 2026

The [stable](https://version.home-assistant.io/stable.json) and [beta](https://version.home-assistant.io/beta.json) channels both reported 2026.12.4. The local tests used Python 3.14.5 on Windows and simulated provider responses.

| Check | Result | Follow-up |
| --- | --- | --- |
| Core 2026.12.0 and 2026.12.4 | 385 passed on each. The direct voice test skipped because these Core versions use separate speech providers. The minimum version run covered 98.13% overall and 100% of the setup flow with branches enabled. | Run the hosted validators and test a distinct beta when available. |
| Install and upgrade | On both Core versions, signed in with a demo account on 1.0.0 and 1.1.0b2 in separate profiles. Restarted each with 1.1.0. The account, configured models, tool choices, subentries and all four entity IDs survived. On Core 2026.12.0, searching for Grok found the integration in Add Integration. | Check the published Marketplace package and update path separately. |
| Provider and voice | Tested sign-in recovery, provider errors, tool use, structured output, speech and media with fixtures. | Try a real account, spoken Assist, Suggest, Decisions and supported media on a test instance. Confirm any usage charges first. |
| Direct voice preview | Feature detection and fallback tested with simulated interfaces. | Check a compatible development build with real capture and playback, silence, cancellation and one tool call. |

See the [release checklist](releasing.md). Results above cover local setup and interfaces. They do not establish account entitlements or real-world latency.
