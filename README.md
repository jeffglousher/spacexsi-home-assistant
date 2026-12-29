# SpaceXSI (Grok) for Home Assistant

Ask Assist which lights are still on. Turn your energy readings into one evening notification. Check a doorstep photo for a delivery. **SpaceXSI (Grok)** lets you use one Grok account for conversation, voice, AI Tasks and image generation in Home Assistant. You don’t need a separate developer API key.

I built this community integration to make everyday AI affordable and consistent. I’m investing in the features you use across Home Assistant, from streaming spoken replies to structured data your automations can use.

Requires **Home Assistant 2026.12 or later** and a [Grok account with access](docs/configure.md#account-access). Models, tools, limits and charges vary by account.

## What can you do with it?

**You choose what Grok can control.** Setup suggests **Device control**, which lets Grok read and control entities you expose to Assist. Clear **AI tools** to remove Grok’s device access. [Set up a separate writing assistant](docs/configure.md#use-two-assistants-on-one-account).

| Talk to your home with Assist | Build an automation with AI Tasks |
| --- | --- |
| Ask which lights are on, then tell Assist which one to leave on. | Turn sensor readings into a [daily energy report](docs/automations.md#summarize-a-daily-energy-report) or extract [a room and a task](docs/automations.md#extract-a-room-and-task-from-a-note) from a maintenance note. |
| ![Assist turns off the kitchen light and leaves the reading lamp on](docs/images/assist-lights.png) | ![Home Assistant notifications showing energy use and appliance status](docs/images/task-notifications.png) |

These Home Assistant screenshots use fictional devices and simulated Grok replies. [Try the household notification script](docs/automations.md#use-generated-text-in-a-script).

## Keep everyday use affordable

Schedule one daily summary instead of sending every sensor update to Grok. Choose a model for each conversation agent and AI Task. You can let Home Assistant handle familiar commands locally and keep your current speech providers. Grok speech, image editing, image generation and video may have separate charges. [Plan your usage](docs/configure.md#manage-usage-and-costs).

<!-- ha-marketplace:exclude-start -->

![SpaceXSI logo](custom_components/spacexsi/brand/logo.png)

## Install

[![Open SpaceXSI in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration)

Follow the [installation guide](docs/install.md) for Marketplace setup, manual installation, and updates. Install from a published release.

<!-- ha-marketplace:exclude-end -->

## Set up your first assistant

Install **SpaceXSI (Grok)** from **Settings → Marketplace**. Home Assistant may open setup immediately. If it requests a restart, follow the prompt in **Settings → System → Repairs**. To open setup yourself, search for **Grok** under **Settings → Devices & services → Add integration** or use this button.

[![Set up SpaceXSI in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=spacexsi)

1. Open the **Grok sign-in page** shown in Home Assistant. Enter the one-time code if needed, review the [requested permissions](docs/configure.md#privacy-and-account-access), approve access and return to Home Assistant.
2. Choose a model and review **AI tools**. Reserve the administrator-only **Home Assistant** tool set for a separate assistant.
3. In **Settings → Voice assistants**, add or edit an assistant and select the Grok conversation agent. In Assist, select that assistant and type “Write a two-line poem about rain.”

[See the sign-in and device access screens](docs/configure.md#what-setup-looks-like).

## Try a photo or an image prompt

- **Camera snapshots** — [Check a doorstep photo for a delivery](docs/automations.md#review-a-camera-snapshot) with an image-capable model.
- **Images** — [Generate an image or edit a local photo](docs/automations.md#generate-or-edit-an-image) with Grok Imagine. You can choose an image model separately from the conversation model.

## Access and privacy

- Sign-in through Grok Build grants profile and email access, token refresh, Grok CLI and API access, and read and write access to Grok conversations and workspaces. Home Assistant stores your tokens.
- Grok can receive conversation history, instructions, exposed entity states, tool results and attachments. AI Tasks can send sensor readings, and **Suggest** can send automation YAML. Grok speech and media generation use `api.x.ai`. [Privacy and account access](docs/configure.md#privacy-and-account-access)
- The administrator-only **Home Assistant** tool set can access unexposed entities and call actions. [Compare tool permissions](docs/configure.md#give-agents-access-to-tools).
- Anyone who has a signed media link and can reach your Home Assistant instance can open the file for one hour.

## Get help

[Report a problem](https://github.com/jeffglousher/spacexsi-home-assistant/issues/new/choose) or suggest a feature. Include versions and steps to reproduce. Keep conversations, account details, media and sign-in codes private.

## Guides

- [Configure assistants and voice](docs/configure.md) for separate agents, follow-up conversations, and tool access.
- [Use AI tasks and media in automations](docs/automations.md) for data and images, video, and temporary share links. Opt in to [experimental Decisions](docs/automations.md#evaluate-information-for-a-decision) to use Grok's estimates in Home Assistant.
- [Development checks and release process](docs/releasing.md) for maintainers.
- [Troubleshoot](docs/troubleshooting.md) if setup, voice, or a model stops working.
