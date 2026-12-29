# Install SpaceXSI

You need **Home Assistant 2026.12 or newer**, a Home Assistant administrator account, and an [eligible Grok account](configure.md#account-access). Use a compatible [published release](https://github.com/jeffglousher/spacexsi-home-assistant/releases).

## Home Assistant Marketplace

1. In **Settings → Marketplace**, search for **Grok** and select **SpaceXSI (Grok)**. Older releases may still appear as **SpaceXSI**.
2. If it is absent from search, select **Add from link** and enter `jeffglousher/spacexsi-home-assistant`. Follow the prompt to connect GitHub if one appears. If prompted for a content type, choose **Integration**. Select **Add**, then open the SpaceXSI page.
3. Select **Install**. Home Assistant may open setup immediately. If it requests a restart, use the repair under **Settings → System → Repairs**.
4. If setup is closed, search for **Grok** under **Settings → Devices & services → Add integration**. [Sign in to Grok and configure an assistant](configure.md#sign-in). The Marketplace uses GitHub to download the integration. Your Grok sign-in is separate.

Home Assistant 2026.12 uses the Marketplace. If you upgraded from HACS, check **Settings → Marketplace** for the repositories Home Assistant migrated. [Home Assistant Marketplace guide](https://www.home-assistant.io/integrations/marketplace/#coming-from-hacs)

![Searching for Grok in Home Assistant finds SpaceXSI (Grok)](images/add-integration.png)

## Manual installation

Use this path if you manage the integration files yourself. A manual install needs access to your Home Assistant configuration directory, which contains `configuration.yaml`.

1. Download and extract the source ZIP for a compatible release. Find the `custom_components/spacexsi` directory inside it.
2. Copy that `spacexsi` directory into `custom_components` under your Home Assistant configuration directory. The resulting path should be `custom_components/spacexsi/manifest.json` relative to your configuration directory.
3. Restart Home Assistant. Open **Settings → Devices & services → Add integration**, select **SpaceXSI (Grok)**, and [sign in](configure.md).

## Update or recover an existing install

- **Marketplace install:** Open **Settings → Updates**, read the release notes, and install the update. Open the restart repair under **Settings → System → Repairs** to restart Home Assistant and load the update.
- **Manual install:** Save a copy of the existing `spacexsi` directory outside `custom_components`. Replace the whole directory with the newer release and restart Home Assistant. A wholesale replacement avoids leaving old Python modules behind.
- **Recover a manual install:** Restore the saved directory to `custom_components/spacexsi` and restart Home Assistant. Follow the release notes if the newer version changed the stored configuration format.

The display name changed in 1.1.0. The integration domain remains `spacexsi`. Keep the existing SpaceXSI integration entry when updating the files so Home Assistant can reuse the account and agent settings. After restarting, select your assistant in Assist and try a typed request, then a spoken one. Check **Settings → Voice assistants** for the selected agent and speech providers if either request fails. See [Troubleshooting](troubleshooting.md) for account errors and uninstall steps.
