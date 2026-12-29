# Configure SpaceXSI (Grok)

## Account access

Sign in with your Grok account through Grok Build. There is no separate developer API key to enter. Access varies by account. A [plan name](https://docs.grok.com/x-subscription/pricing) alone cannot tell you which features will work.

**Try the account you have before changing plans.** [Sign in](#sign-in), choose a model and [select the Grok agent](#choose-an-assistant-and-speech-providers) for your assistant. In Assist, type “Write a two-line poem about rain.” A reply from Grok confirms text access for that model. Speech, images and video can have separate limits or charges.

SpaceXSI refreshes your account’s model list at setup and when the integration loads. The **Model** selector lists model IDs without prices or capability labels. Check the [provider model catalog](https://docs.grok.com/developers/models) and try a sample with the tools, attachments or structured data you need. [Troubleshoot sign-in or access](troubleshooting.md#installation-or-sign-in).

## Manage usage and costs

One sign-in lets you use different models for different jobs. Check what your account includes before scheduling a recurring task or generating media.

- **Start with a routine job.** For a [daily energy report](automations.md#summarize-a-daily-energy-report), choose a model that handles short summaries well. Run the script once a day instead of on every sensor update.
- **Choose a model for each task.** The first AI Task starts with your conversation model. To change it independently, use **Reconfigure AI task** under **Settings → Devices & services → SpaceXSI (Grok)**. Use **Add AI task** for a separate job.
- **Match the model to the job.** To analyze a [doorstep photo](automations.md#review-a-camera-snapshot), choose a **Model** that accepts images and select that task in **Generate data**. **Image model** is for generating and editing images. Its suggested value can appear even if your account lacks access.
- **Let Assist handle familiar commands.** With [**Prefer handling commands locally**](https://www.home-assistant.io/voice_control/assist_create_open_ai_personality/) enabled, Home Assistant can handle recognized commands without calling the Grok conversation agent. Speech recognition and playback use your chosen providers. You can keep both local.
- **Check speech and media charges.** Grok speech recognition, speech synthesis, image generation at any resolution, image editing and video generation use `api.x.ai` with your account’s authorization. Each may use a separate quota or paid credits. Check your account before automating them.

[Entry diagnostics](troubleshooting.md#check-response-performance) include response times and any token counts the provider reports. Token totals exclude speech and media generation. Counters reset when you reload the integration. Check your provider account for actual charges.

## Sign in

1. If setup didn’t open after [installation](install.md), check **Settings → System → Repairs** for a pending restart. Then open **Settings → Devices & services → Add integration** and search for **Grok**.
2. Open **Grok sign-in page** in a browser. You can open it on a different device. Enter the code displayed in Home Assistant if the page has not filled it in.
3. Review the [requested permissions](#privacy-and-account-access), approve access with your Grok account and return to Home Assistant. Setup continues once Grok confirms access.
4. Pick a model, review **Instructions** and **AI tools**, and submit. Home Assistant adds a conversation agent, an AI Task entity, and speech-to-text and text-to-speech entities under your SpaceXSI account.

**Device control is suggested during setup.** Leave it selected to let Grok read and control the entities you [expose to Assist](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/). Clear **AI tools** to remove Grok’s device access. Assist can still handle commands locally. See [how to set up a writing assistant](#use-two-assistants-on-one-account). Reserve the administrator-only **Home Assistant** tool set for a separate agent.

### What setup looks like

These Home Assistant screens use a demo account. Your code and model list will differ.

| Approve your Grok account | Choose a model and tools |
| --- | --- |
| ![SpaceXSI account permissions and example device code](images/sign-in.png) | ![Assist setup with Device control selected and administrator access unchecked](images/assist.png) |

## Choose an assistant and speech providers

In **Settings → Voice assistants**, add or edit an assistant and select the SpaceXSI conversation agent. In Assist, select that assistant and try a typed question. To test **Device control**, try asking for the state of one [exposed entity](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/).

For spoken requests, choose your speech-to-text and text-to-speech providers in the assistant. You can use the Grok speech entities or keep your existing providers. Select a language they both support. Choose a voice in the assistant's text-to-speech settings and adjust speaking speed by reconfiguring the SpaceXSI text-to-speech entity.

SpaceXSI streams replies automatically when Assist requests them. For longer answers, a streaming speech provider can start playing before the reply finishes. Short replies can still use Home Assistant's speech cache. If Grok rejects streaming for your session, SpaceXSI can use the buffered path.

### Direct voice preview

**On Home Assistant 2026.12, use the separate speech providers above.** Direct voice requires a development build with conversation audio input and output and Assist voice detection. The [preview tests](ai-compatibility.md) use simulated audio interfaces.

On a compatible build, select **Direct voice (preview)** when adding or editing a conversation agent. Choose a voice and leave both speech providers unset. To switch back, clear the voice and select the separate providers again.

The agent detects the end of a command locally, then sends the recording to Grok for transcription. Capture accepts up to 16 seconds of audio and times out after 20 seconds. The same model and tools handle the transcript as a text request. Grok speaks the completed answer at normal speed. Replies over 15,000 characters skip audio. For earlier playback and separate speech timing, use the streaming text-to-speech provider. The Labs **Next-generation voice** setting controls wake-word processing separately.

## Use two assistants on one account

For a shared household assistant, keep **Device control** selected and expose the lights you want to use. Ask “Which lights are still on?” If the kitchen light and reading lamp are the only two on, try “Leave the reading lamp on and turn off the other one.” Open **Show details** to see the action Home Assistant took.

For a second assistant that only drafts text, use the same account.

1. Open **Settings → Devices & services → SpaceXSI (Grok)** and choose **Add conversation agent**. Name it **Writing helper**.
2. Pick a model, clear **AI tools** and leave **Web search**, **X search** and **Code interpreter** off. Submit the form.
3. Under **Settings → Voice assistants**, add an assistant named **Writing helper**. Select the new conversation agent. Turn off **Prefer handling commands locally** to skip built-in device commands. Custom sentence triggers can still run first.
4. Open Assist, select **Writing helper** and ask it to draft a recycling reminder. In the same chat, ask for a shorter version. You can copy the result into a notification.

| Household assistant | Writing helper |
| --- | --- |
| ![Assist checks two lights and turns off only the kitchen light](images/assist-lights.png) | ![A writing assistant shortens a recycling reminder](images/writing-helper.png) |

These examples use demo devices and simulated Grok replies. In normal use, the writing assistant sends your text to Grok. Clearing its tools leaves the household assistant's permissions unchanged.

## Give agents access to tools

Open the SpaceXSI entry in **Settings → Devices & services** to add or reconfigure a conversation agent. Every agent can have its own model, instructions, and tools while sharing the same Grok account.

- **No Home Assistant tools** gives Grok a conversation without device access. Clear the **AI tools** selection to use this mode.
- **Device control** is the suggested setting for a new agent. It gives Grok access to the entities you exposed to Assist. Use this for a voice satellite or a shared assistant.
- **Home Assistant** gives an administrator tools to inspect and change Home Assistant itself. In 2026.12 that includes reading automation traces, organizing devices and areas, and configuring integrations and Energy. Create a separate agent for these tasks and use it while signed in as an administrator. Requests from non-admin users and voice satellites fail when this tool set is enabled. [Home Assistant's tool access settings](https://www.home-assistant.io/integrations/llm/)

To give a SpaceXSI agent tools from an external app, add that app through Home Assistant's [MCP Client](https://www.home-assistant.io/integrations/mcp/) and select its tools under **AI tools** for the agent. To give an external AI app access to Home Assistant, use Home Assistant's [MCP Server](https://www.home-assistant.io/integrations/mcp_server/).

**Web search**, **X search** and **Code interpreter** are separate options. Grok runs these tools when your account and model support them.

## Continue a conversation

Ask follow-ups in the same Assist chat. A new chat starts with fresh context. In a script or a client that calls [`conversation.process`](https://www.home-assistant.io/actions/conversation.process/), pass the earlier result's `conversation_id` and use the same agent for each follow-up.

SpaceXSI accepts JPEG, PNG, WebP and ICO images and PDF files when the selected model supports them. The model can use those files on follow-ups in the same chat while the agent, account, and model stay the same. SpaceXSI keeps up to 20 MiB of attachments per active conversation. It drops the oldest attachments when their chat runs out of room and can clear cached files from older chats to make room across conversations. Reattach a file if it has dropped out of context or after restarting Home Assistant.

## Privacy and account access

Home Assistant stores the OAuth tokens for the account. The integration entry uses the account name or email as its title. Sign-in uses the Grok Build public OAuth client and grants profile and email access, token refresh, Grok CLI and API access, and read and write access to Grok conversations and workspaces. SpaceXSI fetches the account's available model list at setup and when the integration loads.

Home Assistant keeps the active chat history. SpaceXSI sends relevant messages, instructions and tool results to the Grok subscription proxy and requests `store: false` through the Responses API. With **Device control**, this context can include exposed entity names, areas and states. Follow-ups can resend earlier attachments and encrypted reasoning in that chat. SpaceXSI keeps those items in memory for the session. The provider's [terms](https://x.ai/legal/terms-of-service) and [privacy policy](https://x.ai/legal/privacy-policy) govern how it handles requests.

Speech and generated-media requests send inputs to `api.x.ai` with the account's authorization. Setting SpaceXSI as your preferred data task also lets Home Assistant's **Suggest** feature send automation YAML and other relevant context when you use it. Choose carefully which entity states, instructions, and files you send.
