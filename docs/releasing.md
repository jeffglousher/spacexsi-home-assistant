# Release SpaceXSI

SpaceXSI is listed in the [Marketplace catalog](https://github.com/hacs/default/pull/15705). Publish routine updates in [this repository](https://github.com/jeffglousher/spacexsi-home-assistant/releases). The catalog follows new releases automatically. Check the catalog entry separately if you move or rename the repository.

## Check the candidate

Review the [AI feature comparison and outstanding checks](ai-compatibility.md) before choosing a release channel.

1. Use Python 3.14 in an isolated environment. Install the packages from the `client-tests` job in [Validate](../.github/workflows/validate.yml) and run its formatting, lint, type, test and coverage commands from the repository root. The setup flow must reach 100% including branches, and each integration module must exceed 95%. Review uncovered paths that affect sign-in, cloud failures, or user data.
2. On a test Home Assistant, verify device-code setup and same-account reauthentication. Try a two-turn Assist conversation with an exposed entity and use a separate administrator agent to read a test automation. Run a spoken Assist turn, **Suggest** on a test automation, and **Evaluate** with a synthetic camera snapshot. Exercise any changed media actions, including their error paths.
3. When the Responses path changes, test it through the subscription endpoint. Check that follow-up requests reuse the conversation key and replay the earlier reasoning and tool items unchanged. Use a long, stable prefix and check `usage.input_tokens_details.cached_tokens` when the endpoint reports it. A prompt that includes the current time can change on each turn and reduce cache reuse. For streaming changes, check that a long Assist reply begins speaking before the response finishes, a cancelled turn releases its streams, and one complete tool call produces one action.
4. Confirm the version in `custom_components/spacexsi/manifest.json` and the minimum Home Assistant version in `hacs.json`. Review the committed tree and release notes for test data, credentials, and local artifacts before pushing.

Keep live test records private. For a bug report, share the Home Assistant and SpaceXSI versions, model, reproduction steps, and error code. Leave out transcripts, attachments, and sign-in details.

## Maintain the subscription client

SpaceXSI includes its client in `_client`. The published `spacexai-subscription-client` 0.1.3 supplies a narrower API. The integration also needs streaming speech, transcription, media and Home Assistant session handling. Keep the embedded client until a published library supports those interfaces and passes the integration tests. Do not install both clients as runtime dependencies.

For authentication or Responses changes, run `python script/check_client.py ../spacexai-client` against a trusted checkout of the library version being compared. It loads the constants from that checkout and compares the 16 shared sign-in, version, header and timeout settings. The clients have different user agents. Review any differences and run both test suites when changing shared behavior. The settings check cannot verify endpoint behavior.

The TTS platform keeps a named engine because Core rejects a missing engine name. Preserve the configured subentry title and check it when testing upgrades.

## Publish a GitHub release

For automated publishing, commit the manifest change and a release note in `docs/<version>.md`. Run **Actions → Publish SpaceXSI** on the candidate branch for beta or on main for stable. Enter the exact version and choose the channel. Validation and stable/beta compatibility must pass. The development job is advisory. If GitHub creates a tag but publication fails, verify the tag points at the validated commit before completing the release manually.

For manual publication, follow these steps.

1. Set a new `version` in `custom_components/spacexsi/manifest.json`. Raise the minimum in `hacs.json` only when older Core versions can no longer run the integration.
2. Push the reviewed changes and check that **Validate** passes tests, hassfest and HACS validation on the release commit. Run **Home Assistant AI compatibility** for current stable and beta coverage. When both channels point to one build, that build runs once.
3. In **Releases → Draft a new release**, target the tested commit and use exactly the manifest version as the tag. Put upgrade steps and minimum versions first. Publish the GitHub release with its notes. Marketplace uses GitHub's source archive for this layout.
4. For a trial such as `1.1.0b1`, check **Set as a pre-release**. Testers turn on **Pre-release** for SpaceXSI in Marketplace. For the stable release, change the manifest to the final version, repeat validation, and publish a regular release with the matching tag.
5. Verify the [Marketplace listing](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration), a clean install, and an upgrade retaining entity IDs. Catalog generation runs every four hours and Home Assistant fetches it every six hours. Allow time for both before investigating a missing update.

See [Home Assistant releases and updates](https://contributors.home-assistant.io/marketplace/guides/releases/).
