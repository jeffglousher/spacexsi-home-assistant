# Troubleshoot SpaceXSI

## Check response performance

The following measurements are available in 1.1.0. Under **responses**, compare these milestones. Each records a sample count, total time and most recent time in milliseconds.

- **first_text** measures time from turn start to the first text received, including any earlier tool-only responses. Buffered requests measure time until the complete response arrives.
- **transcription** starts after the speech-to-text provider has received and prepared the recording. It includes getting a valid token and waiting for a successful transcript.
- **first_audio** measures time from the first usable input text to the first audio bytes from the text-to-speech provider. It excludes speaker buffering. **speech_fallbacks** counts switches from streaming to buffered speech.

These samples combine activity across the agents and tasks on one SpaceXSI entry. Only SpaceXSI’s separate speech providers record **transcription** and **first_audio**. Other speech providers and the Direct voice preview leave both unchanged. A cached speech response, a cancelled turn or a turn with no text can also leave a measurement unchanged. To check one assistant, compare sample counts before and after a single request while the other agents and tasks are idle.

Download diagnostics from the SpaceXSI integration entry. Under `responses`, compare completed, failed and cancelled turns, the last and total elapsed milliseconds, tool calls and streaming fallbacks. Timing includes tool calls. One turn can contain multiple provider responses. Token totals cover only responses with usage data, so check `responses_with_usage` against `responses` before estimating usage. These counters reset on entry reload or restart. Turn and token counts exclude speech, video and image generation and contain no prompts or replies.

The `image_models` list comes from the account catalog at setup. If your model is missing, reload the entry to refresh it or enter a custom image model in the task settings.

## Installation or sign-in

- **Grok requires a newer client (HTTP 426).** Check the Marketplace for an update. Repeating sign-in will not update the client. If the latest version still fails, include the versions and HTTP status in a bug report.
- **An account works on the Grok website but setup fails.** Verify which account signed in and whether it can use the requested service. Website access alone does not establish access to the models or media endpoints.
- **SpaceXSI is missing from Add integration.** Check that Home Assistant is at least 2026.12. If the Marketplace requests a restart, open **Settings → System → Repairs**. For a manual install, check the `custom_components/spacexsi/manifest.json` path in your configuration directory and restart.
- **Marketplace cannot add the repository.** Check that your Home Assistant Marketplace is connected to GitHub and that the release is visible on GitHub. See [Marketplace troubleshooting](https://www.home-assistant.io/integrations/marketplace/#troubleshooting).
- **The sign-in code expired.** Submit the retry form in Home Assistant for a new code. Keep the Home Assistant setup open and return to it after approving the code.
- **Home Assistant asks you to sign in again.** Reauthenticate with the same Grok account to keep the integration and agents. Check which account the browser is using if Home Assistant reports that the account does not match.
- **The model list is empty or access was denied.** Check your Grok subscription and model access. Once access is restored, retry setup or reload the SpaceXSI entry.

## Conversation or voice

- **A model is no longer available.** Reload SpaceXSI to refresh the account’s model list. The next conversation or data request checks the selected model against that list. Reconfigure the affected agent or AI Task to choose another model. This check skips image and video generation. For image access, check **Image model** separately.
- **Text works but voice fails.** Open the assistant settings and verify its speech-to-text and text-to-speech providers, languages, and voice. Try a text question first, then a short voice request. Check **Settings → System → Logs** for errors from the stage that failed.
- **A voice satellite cannot use the agent.** Check whether the agent has the administrator-only **Home Assistant** tool set enabled. Select an agent with **Device control** and confirm the intended entities are exposed. [Configure tool access](configure.md#give-agents-access-to-tools)
- **A follow-up forgets earlier context.** Stay in the same Assist chat or pass the same `conversation_id` with the same agent and model in your calls. Reattach files that have dropped out of context. [Continue a conversation](configure.md#continue-a-conversation)
- **Grok is limiting requests, unreachable, or taking too long to respond.** Give it time and try a short text request in Assist. For an unreachable service, check that Home Assistant can reach the internet. If a conversation already ran a Home Assistant action before the reply failed, check the device state before repeating the request.

## Media actions

- **A media action fails when called from YAML.** Set `response_variable` on the action and choose local media if it expects a file. For video generation, check that Home Assistant has a local media directory and your account can use the selected model.
- **A share link stopped loading.** Share it again if it expired. Check that the recipient can reach the Home Assistant address used in the link. A signed link grants access to the file, while network access still depends on your Home Assistant setup.

## Report an issue or remove the integration

Open a [SpaceXSI issue](https://github.com/jeffglousher/spacexsi-home-assistant/issues) with your Home Assistant and SpaceXSI versions, the steps that reproduce the problem, and the exact error. Review any [logs or downloaded diagnostics](https://www.home-assistant.io/docs/configuration/troubleshooting/#debug-logs-and-diagnostics) and remove private data before sharing them. Keep sign-in codes, tokens, signed URLs, and conversation contents private.

To remove the account from Home Assistant, delete the SpaceXSI entry in **Settings → Devices & services**. To remove the integration files as well, uninstall SpaceXSI in the Marketplace, or remove the manually installed `custom_components/spacexsi` directory and restart. Use your Grok account controls to revoke the provider-side access grant or manage data already sent.
