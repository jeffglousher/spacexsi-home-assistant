# Configure SpaceXSI (Grok)

## Account access

SpaceX Super Intelligence (SpaceXSI) provides Grok. This community project connects using device-code sign-in from Grok Build. There is no separate developer API key to enter. Check the permissions on the approval screen before continuing.

[The X Subscription](https://docs.grok.com/x-subscription/pricing) is the current plan family. Existing SuperGrok and other legacy plans can continue. A plan name alone does not guarantee access through this integration. Check your account before buying or changing a plan. This integration does not connect to Grok Bot.

Home Assistant loads your account's model list during setup and whenever the entry loads. Choose a conversation model for each agent, and a separate model for AI Tasks if you like. The [provider model catalog](https://docs.grok.com/developers/models) describes models such as Grok 4.7 and dedicated speech and media services. It does not determine which of them your account can use here. A model listed by Grok Build may not support Assist tools, attachments or structured data. Use a short text request first. The image picker includes the suggested model even if the catalog omits it. If your account cannot use that model, choose an available image model in the AI Task settings.

## Sign in

1. Open **Settings → Devices & services → Add integration** and search for **SpaceXSI (Grok)**.
2. Open **Grok sign-in page** in a browser. You can open it on a different device. Enter the code displayed in Home Assistant if the page has not filled it in.
3. Review the requested access, approve it with your Grok account and return to Home Assistant. It continues once Grok confirms access. Device-code setup needs only your Grok sign-in.
4. Pick a model, review **Instructions** and **AI tools**, and submit. Home Assistant adds a conversation agent, an AI Task entity, and speech-to-text and text-to-speech entities under your SpaceXSI account.

**Device control is suggested during setup.** Leave it selected to let Grok control the entities you [expose to Assist](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/). To start with chat only, clear **AI tools**. Reserve the administrator-only **Home Assistant** tool set for a separate agent.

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

On Core builds with conversation audio input and output and Assist voice detection, choose **Direct voice (preview)** when adding or editing a conversation agent. Select a voice and use a pipeline with both speech providers unset. Core 2026.12.2 uses the separate speech providers. Clear the voice to return to that setup.

The agent detects the end of one spoken command locally, sends the recording to Grok for transcription, and runs the transcript through the same model and tools as a text turn. It sends the final answer to Grok for speech synthesis. This mode waits for the full answer before playback. For speech that starts during a long reply, use the separate streaming TTS provider. The Home Assistant Labs **Next-generation voice** setting controls wake-word processing separately.

## Use two assistants on one account

For a shared household assistant, keep **Device control** selected and expose the lights you want to use. Ask “Which lights are still on?” If the kitchen light and reading lamp are the only two on, try “Leave the reading lamp on and turn off the other one.” Open **Show details** to see the action Home Assistant took.

For a second assistant that only drafts text, use the same account.

1. Open **Settings → Devices & services → SpaceXSI (Grok)** and choose **Add conversation agent**. Name it **Writing helper**.
2. Pick a model, clear **AI tools** and leave web search, X search and code execution off. Submit the form.
3. Under **Settings → Voice assistants**, add an assistant named **Writing helper**. Select the new conversation agent. Turn off **Prefer handling commands locally** so local device commands do not run before the request reaches the agent.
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

Web search, X search, and code execution are separate options. Grok runs these tools when your account and model support them.

## Continue a conversation

Ask follow-ups in the same Assist chat. A new chat starts with fresh context. In a script or a client that calls [`conversation.process`](https://www.home-assistant.io/actions/conversation.process/), pass the earlier result's `conversation_id` and use the same agent for each follow-up.

SpaceXSI accepts JPEG, PNG, WebP and ICO images and PDF files when the selected model supports them. The model can use those files on follow-ups in the same chat while the agent, account, and model stay the same. SpaceXSI keeps up to 20 MiB of attachments per active conversation. It drops the oldest attachments when their chat runs out of room and can clear cached files from older chats to make room across conversations. Reattach a file if it has dropped out of context or after restarting Home Assistant.

## Privacy and account access

Home Assistant stores the OAuth tokens for the account. The integration entry uses the account name or email as its title. Sign-in uses the Grok Build public OAuth client and grants profile and email access, token refresh, Grok CLI and API access, and read and write access to Grok conversations and workspaces. SpaceXSI fetches the account's available model list at setup and when the integration loads.

Home Assistant keeps the active chat history. SpaceXSI sends relevant messages, instructions, and tool results to the Grok subscription proxy and requests `store: false` through the Responses API. Follow-ups can resend earlier attachments and encrypted reasoning in that chat. SpaceXSI keeps those items in memory for the session. The provider's [terms](https://x.ai/legal/terms-of-service) and [privacy policy](https://x.ai/legal/privacy-policy) govern how it handles requests.

Speech and generated-media requests send inputs to `api.x.ai` with the account's authorization. Setting SpaceXSI as your preferred data task also lets Home Assistant's **Suggest** feature send automation YAML and other relevant context when you use it. Choose carefully which entity states, instructions, and files you send.
