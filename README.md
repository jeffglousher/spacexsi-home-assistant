# SpaceXSI for Home Assistant

Use Grok as an Assist conversation agent, give different assistants their own models and tools, and run Home Assistant AI tasks for text and images. SpaceXSI also provides speech recognition, text-to-speech, and video generation.

SpaceXSI is a community integration for Home Assistant 2026.12 or newer. It connects to your Grok subscription through an unofficial API. Available models, tools, and usage depend on your account.

<!-- ha-marketplace:exclude-start -->

![SpaceXSI logo](custom_components/spacexsi/brand/logo.png)

## Install

[![Open SpaceXSI in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration)

Follow the [installation guide](docs/install.md) for Marketplace setup, manual installation, and updates. Install from a published release.

<!-- ha-marketplace:exclude-end -->

## Quick start

[![Set up SpaceXSI in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=spacexsi)

1. After installation, open **Settings → Devices & services → Add integration** and select **SpaceXSI**.
2. Open the **Grok sign-in page** shown in Home Assistant. Enter the one-time code if needed, approve access, and return to Home Assistant.
3. Choose a model and review **AI tools**. Setup suggests **Device control** for devices you expose to Assist. Clear the selection for a general-purpose assistant without device access.
4. In **Settings → Voice assistants**, choose your new Grok conversation agent. Open Assist, select the assistant, and try a text question before setting up speech.

## Access and privacy

- Device-code sign-in grants profile and email access, token refresh, Grok CLI and API access, and read and write access to Grok conversations and workspaces. Home Assistant stores the tokens for your account.
- Requests can send chat history, instructions, attachments, tool results, audio, or media prompts to Grok. The administrator-only **Home Assistant** tool set can access unexposed entities and call actions. [Privacy and account access](docs/configure.md#privacy-and-account-access)
- Anyone who has a signed media link and can reach your Home Assistant instance can open the file for one hour.

## Guides

- [Configure assistants and voice](docs/configure.md) for separate agents, follow-up conversations, and tool access.
- [Use AI tasks and media in automations](docs/automations.md) for data and images, video, and temporary share links. Opt in to [experimental Decisions](docs/automations.md#evaluate-information-for-a-decision) to use Grok's estimates in Home Assistant.
- [Development checks and release process](docs/releasing.md) for maintainers.
- [Troubleshoot](docs/troubleshooting.md) if setup, voice, or a model stops working.
