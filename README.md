# SpaceXSI for Home Assistant

![SpaceXSI logo](custom_components/spacexsi/brand/logo.png)

Use Grok in Assist, configure separate AI agents, run AI tasks, and add speech recognition and synthesis to your voice pipelines. An administrator can also generate videos and create temporary links to local media.

SpaceXSI is a community integration that uses the unofficial Grok subscription API. You need a Grok subscription that permits browser sign-in and access to the features you want to use.

Requires Home Assistant 2026.12 or newer.

<!-- ha-marketplace:exclude-start -->

## Install

[![Open SpaceXSI in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration)

You can also go to **Settings → Marketplace → Add from link**, enter `jeffglousher/spacexsi-home-assistant`, then install **SpaceXSI**. Connect GitHub if prompted.

For a manual install, copy the `spacexsi` folder from the release's `custom_components` directory into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant. If you're replacing an existing SpaceXSI build, leave its integration entry in place to keep your account and agents.

<!-- ha-marketplace:exclude-end -->

## Sign in

Once installed, go to **Settings → Devices & services → Add integration**, select **SpaceXSI**, and open the browser sign-in link. Enter the displayed code if it is missing from the page. After sign-in, choose a model and configure the initial conversation agent.

## Configure agents and speech

- **Conversation agents** can have different models, instructions, and tool settings on the same account. Add or reconfigure them from the SpaceXSI integration entry. Assist checks sentence triggers before calling the agent. Direct `conversation.process` calls and follow-up turns skip that check.
- **AI tools** control Home Assistant access. Device control only sees entities you [expose to Assist](https://www.home-assistant.io/voice_control/voice_remote_expose_devices/). The **Home Assistant** tool set has broader access and is available only to administrators. Clear the selection to disable Home Assistant tools. Web search, X search, and code execution are separate provider options.
- **AI tasks** can generate text, structured data, and images. Image editing uses supported image attachments. Change **Image model** under the AI task's settings if your account uses a different Grok Imagine model.
- **Speech** provides Grok speech-to-text and text-to-speech entities. Select the desired providers in your voice assistant settings. Choose a supported voice and speed for speech synthesis.
- **Video** is available through `spacexsi.generate_video`. It takes a prompt and can use a local image as input. The action saves the video in Home Assistant's local media directory and returns a link valid for one hour. The separate `spacexsi.publish_media` action creates the same kind of link for an existing local image or video. Both actions require administrator access. Anyone with a link can use it until it expires.

## Privacy and account access

Browser sign-in uses the Grok Build public OAuth client. Its grant covers profile and email, token refresh, Grok CLI and API access, and reading and writing conversations and workspaces. Home Assistant stores the OAuth tokens and the integration entry uses your account name or email as its title. The account's model catalog is fetched during setup and when the integration loads.

Requests send the input and any needed context to the provider. Depending on the feature, that can include conversation history, configured instructions, Home Assistant tool results, attachments, audio, or image and video prompts. Tool results can include data outside Assist exposure when a broader tool set is selected. Usage, availability, and charges depend on your subscription and the provider's [terms](https://x.ai/legal/terms-of-service) and [privacy policy](https://x.ai/legal/privacy-policy).

## Recovery

- If the one-time code expires, use the setup form to request a new one.
- If Home Assistant asks you to sign in again, use the same account. This preserves the entry and its agents.
- If the provider removes a conversation or data model, reload the integration to refresh the model list, then reconfigure the affected agent or AI task. If your image model is unavailable, enter a supported Grok Imagine model in the AI task's settings.
- If the provider denies a feature, check your subscription and model access.
- Remove SpaceXSI through **Settings → Devices & services**. Removing the entry stops its use in Home Assistant. Review the provider's account controls for data already sent.

Report issues on this repository. Review any downloaded diagnostics for private information before sharing them.
