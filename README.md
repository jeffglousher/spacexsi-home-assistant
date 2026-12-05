# SpaceXSI for Home Assistant

Use Grok in Assist, configure separate AI agents, run AI tasks, and add speech recognition and synthesis to your voice pipelines. An administrator can also generate videos and create temporary links to local media.

SpaceXSI is a community integration for Home Assistant 2026.12 or newer. It uses an unofficial connection to your Grok subscription. Features and usage limits depend on your account, model, and subscription.

<!-- ha-marketplace:exclude-start -->

![SpaceXSI logo](custom_components/spacexsi/brand/logo.png)

## Install

[![Open SpaceXSI in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration)

You can also go to **Settings → Marketplace → Add from link**, enter `jeffglousher/spacexsi-home-assistant`, then install **SpaceXSI**. Connect GitHub if prompted.

For a manual install, copy the `spacexsi` folder from the release's `custom_components` directory into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant. If you're replacing an existing SpaceXSI build, leave its integration entry in place to keep your account and agents.

<!-- ha-marketplace:exclude-end -->

## Sign in

After installation, go to **Settings → Devices & services → Add integration** and select **SpaceXSI**.

[![Set up SpaceXSI in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=spacexsi)

1. Open **Grok sign-in page** in a browser. You can use another device. Enter the code shown in Home Assistant if the page hasn't already filled it in.
2. Approve sign-in with your Grok subscription account. Home Assistant continues when Grok confirms. Setup uses a device code and needs only your Grok sign-in.
3. Pick a model and review **Instructions** and **AI tools** for your first conversation agent. Setup also adds an AI Task, speech-to-text, and text-to-speech entity for the account.

## Use Grok in Assist

In **Settings → Voice assistants**, create or edit an assistant and choose your SpaceXSI conversation agent. Try it in Assist with a text question first. For voice, select the Grok speech providers in that assistant and choose a language they both support. The assistant's text-to-speech settings control the voice. The SpaceXSI text-to-speech entity settings control speaking speed. Assist waits for the finished reply before playing it.

Use the SpaceXSI integration entry to add or reconfigure separate conversation agents for the same account. Each can have its own model, instructions, and tool settings. For a follow-up, stay in the same Assist chat. If you call `conversation.process` from a script, pass the `conversation_id` from the previous response. Start a new chat to reset the conversation context.

- New agents suggest **Device control**, which lets Grok work with entities you [expose to Assist](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/). Clear **AI tools** for an assistant that only answers questions.
- Use a separate agent for the **Home Assistant** tool set. It can access unexposed entities and call actions without asking you first. Requests from voice satellites and non-administrator users fail when this tool set is enabled. See [Home Assistant's tool access settings](https://www.home-assistant.io/integrations/llm/).
- Enable web search, X search, or code execution per agent when available to your account. Grok runs these provider tools.

## Use AI tasks and media in automations

In **Settings → System → AI**, select **Grok AI Task** for **Data generation tasks** or **Image generation tasks** to use it as the default. You can also select the entity in each action.

- Use [`ai_task.generate_data`](https://www.home-assistant.io/actions/ai_task.generate_data/) for text or structured data. Save the action response in a variable and read its `data` field in the next step. Where the chosen model accepts attachments, it can receive JPEG, PNG, or PDF files up to 20 MiB in total.
- Use [`ai_task.generate_image`](https://www.home-assistant.io/actions/ai_task.generate_image/) to generate a picture. For editing, attach up to five JPEG or PNG images, up to 20 MiB in total. Change **Image model** on the AI Task entity to choose another Grok Imagine model.

Use another AI Task provider for Home Assistant **Decisions** (`ai_task.evaluate`).

### Video and share links

Choose your SpaceXSI account and enter a prompt in the action editor for `spacexsi.generate_video`. You can attach a local image and set the duration, up to 15 seconds. The action saves the video in Home Assistant's local media. Video generation can take several minutes and may use paid credits.

Use `spacexsi.publish_media` for an existing local image or video. Both actions require administrator access and return a `url` that grants access for one hour to anyone who has the link and can reach your Home Assistant instance. When using either in YAML, save the response with `response_variable`. This example shares a file that already exists in local media.

```yaml
action: spacexsi.publish_media
data:
  media:
    media_content_id: media-source://media_source/local/example.mp4
    media_content_type: video/mp4
response_variable: shared_media
```

Use `{{ shared_media.url }}` in the next step of your script or automation.

## Privacy and account access

Browser sign-in uses the Grok Build public OAuth client. Its grant covers profile and email, token refresh, Grok CLI and API access, and reading and writing conversations and workspaces. Home Assistant stores the OAuth tokens and the integration entry uses your account name or email as its title. The account's model catalog is fetched during setup and when the integration loads.

Home Assistant keeps your active chat history. Conversation and data tasks send relevant messages, instructions, and tool results to the Grok subscription proxy with `store` set to `false` on the Responses API. When Grok returns encrypted reasoning, Home Assistant keeps it for the active conversation and sends it back for follow-ups. The provider's [terms](https://x.ai/legal/terms-of-service) and [privacy policy](https://x.ai/legal/privacy-policy) govern how it handles your data. Attachments are sent with the turn that includes them and its tool calls. Reattach a file if you want Grok to read it again on a later turn.

Speech and media requests send their inputs to `api.x.ai` with the same account authorization. If SpaceXSI is your preferred data task, using **Suggest** when editing an automation can send its YAML and Home Assistant context to Grok. Check your account's usage limits before using image, video, or speech features in frequent automations.

## Recovery

- If the one-time code expires, submit the retry form to request a new one.
- If Home Assistant asks you to sign in again, use the same account. This preserves the entry and its agents.
- If Assist can answer in text but fails in voice, check the selected speech providers and their languages in your voice assistant settings. Check **Settings → System → Logs** for speech provider errors.
- If the provider removes a conversation or data model, reload the integration to refresh the model list, then reconfigure the affected agent or AI task. If your image model is unavailable, enter a supported Grok Imagine model in the AI task's settings.
- If the provider denies a feature, check your subscription and model access. Reload SpaceXSI if access changed after the integration failed to load.
- Remove SpaceXSI through **Settings → Devices & services**. Removing the entry stops its use in Home Assistant. Review the provider's account controls for data already sent.

Report issues on this repository. Review any downloaded diagnostics for private information before sharing them.
