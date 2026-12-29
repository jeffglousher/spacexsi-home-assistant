# SpaceXSI (Grok) for Home Assistant

Use your Grok account with Assist and AI Tasks. Give each assistant its own model and tools, talk to your home, and generate images. No separate developer API key required.

This community integration requires Home Assistant **2026.12 or later** and an eligible Grok account. It uses the Grok Build sign-in flow. Models, tools, limits and charges depend on your account. [Check account access](docs/configure.md#account-access).

## What can you do with it?

| Talk to your home with Assist | Build an automation with AI Tasks |
| --- | --- |
| Ask which lights are on, then tell Assist which one to leave on. | Turn a few readings into a [daily energy report](docs/automations.md#summarize-a-daily-energy-report) or a [household update](docs/automations.md#use-generated-text-in-a-script). |
| ![Assist turns off the kitchen light and leaves the reading lamp on](docs/images/assist-lights.png) | ![Home Assistant notifications showing energy use and appliance status](docs/images/task-notifications.png) |

These Home Assistant screenshots use fictional devices and simulated Grok replies.

You can also [draft reminders with a chat-only assistant](docs/configure.md#use-two-assistants-on-one-account) or [turn a maintenance note into fields a script can read](docs/automations.md#extract-a-room-and-task-from-a-note).

<!-- ha-marketplace:exclude-start -->

![SpaceXSI logo](custom_components/spacexsi/brand/logo.png)

## Install

[![Open SpaceXSI in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration)

Follow the [installation guide](docs/install.md) for Marketplace setup, manual installation, and updates. Install from a published release.

<!-- ha-marketplace:exclude-end -->

## Set up your first assistant

[![Set up SpaceXSI in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=spacexsi)

1. After installation, open **Settings → Devices & services → Add integration** and search for **SpaceXSI (Grok)**.
2. Open the **Grok sign-in page** shown in Home Assistant. Enter the one-time code if needed, approve access, and return to Home Assistant.
3. Choose a model and review **AI tools**. **Device control** is suggested. It lets Grok control devices you expose to Assist. Clear the selection for chat without device access.
4. In **Settings → Voice assistants**, choose your new Grok conversation agent. Open Assist, select the assistant, and try a text question before setting up speech.

[See the sign-in and device access screens](docs/configure.md#what-setup-looks-like).

## Try a photo or an image prompt

- **Camera snapshots** — [Check a doorstep photo for a delivery](docs/automations.md#review-a-camera-snapshot) with an image-capable model.
- **Images** — [Generate an image or edit a local photo](docs/automations.md#generate-or-edit-an-image) with Grok Imagine. You can choose an image model separately from the conversation model.

## Access and privacy

- Device-code sign-in grants profile and email access, token refresh, Grok CLI and API access, and read and write access to Grok conversations and workspaces. Home Assistant stores the tokens for your account.
- Requests can send chat history, instructions, attachments, tool results, audio, or media prompts to Grok. The administrator-only **Home Assistant** tool set can access unexposed entities and call actions. [Privacy and account access](docs/configure.md#privacy-and-account-access)
- Anyone who has a signed media link and can reach your Home Assistant instance can open the file for one hour.

## Get help

[Report a problem](https://github.com/jeffglousher/spacexsi-home-assistant/issues/new/choose) or suggest a feature. Include versions and steps to reproduce. Keep conversations, account details, media and sign-in codes private.

## Guides

- [Configure assistants and voice](docs/configure.md) for separate agents, follow-up conversations, and tool access.
- [Use AI tasks and media in automations](docs/automations.md) for data and images, video, and temporary share links. Opt in to [experimental Decisions](docs/automations.md#evaluate-information-for-a-decision) to use Grok's estimates in Home Assistant.
- [Development checks and release process](docs/releasing.md) for maintainers.
- [Troubleshoot](docs/troubleshooting.md) if setup, voice, or a model stops working.
