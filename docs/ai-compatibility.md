# SpaceXSI AI feature audit

Reviewed December 14, 2026 against Home Assistant Core 2026.12.2. The [stable](https://version.home-assistant.io/stable.json) and [beta](https://version.home-assistant.io/beta.json) channels both reported that version. The baseline is [SpaceXSI 1.0.0](https://github.com/jeffglousher/spacexsi-home-assistant/releases/tag/1.0.0). Candidate features below require an updated installation.

## What Home Assistant can use

The comparison covers [Home Assistant AI](https://www.home-assistant.io/docs/ai/) and its [AI Task interfaces](https://www.home-assistant.io/integrations/ai_task/). Individual model, account and region limits still apply. The reference columns describe the Core integrations for [OpenAI](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/openai_conversation), [Google](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/google_generative_ai_conversation) and [Anthropic](https://github.com/home-assistant/core/tree/2026.12.2/homeassistant/components/anthropic).

| Home Assistant capability | OpenAI | Google | Anthropic | SpaceXSI 1.0.0 | Candidate |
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

| Evidence | Result | Remaining check |
| --- | --- | --- |
| Core 2026.12.0 minimum and 2026.12.2 stable | 313 passed on each, one development audio test skipped on each. 90% coverage on stable. | Run the compatibility workflow again when a distinct beta ships. |
| Development conversation modules and voice segmenter over 2026.12.2 | 314 passed with simulated voice detector scores. | Verify on a full development build with a real microphone, silence, cancellation, a tool call and playback. |
| Grok subscription | Automated tests use provider fixtures. | Verify login and recovery, structured suggestions, Decisions, media formats, editing and voice on a test account. Check charges before generating media. |
| Marketplace upgrade | Catalog inclusion approved. | Follow the [release checklist](releasing.md) to test a clean installation and an upgrade from 1.0.0 before promoting a pre-release. |

No production deployment or live account tests were part of this audit. The comparison covers the Home Assistant interfaces above. It does not establish support for every experimental Grok endpoint.
