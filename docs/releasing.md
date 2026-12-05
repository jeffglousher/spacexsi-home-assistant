# Release SpaceXSI

SpaceXSI is a Home Assistant custom integration. The Marketplace installs `custom_components/spacexsi` from a GitHub release. The community catalog lets people find it by name. A published repository can also be added by link before the catalog accepts it.

## Check the candidate

1. Use Python 3.14 in an isolated environment. Install the packages from the `client-tests` job in [Validate](../.github/workflows/validate.yml) and run its test and coverage commands from the repository root. Review uncovered paths that affect sign-in, cloud failures, or user data.
2. On a test Home Assistant, verify device-code setup and same-account reauthentication. Try a two-turn Assist conversation with an exposed entity and use a separate administrator agent to read a test automation. Run a spoken Assist turn, **Suggest** on a test automation, and **Evaluate** with a synthetic camera snapshot. Exercise any changed media actions, including their error paths.
3. When the Responses path changes, test it through the subscription endpoint. Check that follow-up requests reuse the conversation key and replay the earlier reasoning and tool items unchanged. Use a long, stable prefix and check `usage.input_tokens_details.cached_tokens` when the endpoint reports it. A prompt that includes the current time can change on each turn and reduce cache reuse. For streaming changes, check that a long Assist reply begins speaking before the response finishes, a cancelled turn releases its streams, and one complete tool call produces one action.
4. Confirm the version in `custom_components/spacexsi/manifest.json` and the minimum Home Assistant version in `hacs.json`. Review the committed tree and release notes for test data, credentials, and local artifacts before pushing.

Keep live test records private. For a bug report, share the Home Assistant and SpaceXSI versions, model, reproduction steps, and error code. Leave out transcripts, attachments, and sign-in details.

## Publish a GitHub release

1. Create the public repository `jeffglousher/spacexsi-home-assistant` with issues enabled. Set the repository description to “Grok subscription integration for Home Assistant Assist and AI tasks” and use topics such as `home-assistant`, `home-assistant-integration`, `grok`, and `assist`.
2. Push the reviewed candidate to the default branch. Check that **Validate** passes tests, hassfest, and HACS validation on that commit. Save the passing HACS and hassfest workflow links for the catalog submission.
3. In **Releases → Draft a new release**, create the tag matching `manifest.json` and target the tested commit. For the first stable release, use `1.0.0`. Put minimum-version and upgrade instructions first in the release notes. Publish the release once the checks pass. GitHub's source archive is sufficient for this repository layout.
4. Try the [Marketplace install link](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jeffglousher&repository=spacexsi-home-assistant&category=integration) on a test instance. Confirm the displayed release, installation, and setup flow.

See the Home Assistant guides for [publishing an integration](https://contributors.home-assistant.io/marketplace/guides/integrations/) and [releases and updates](https://contributors.home-assistant.io/marketplace/guides/releases/).

## Submit to the catalog

In your personal fork of [`hacs/default`](https://github.com/hacs/default), create a branch from `master`. Add `jeffglousher/spacexsi-home-assistant` to the `integration` file in case-insensitive alphabetical order. Open the pull request from that branch and complete its template with the published release link and passing HACS and hassfest links. Leave reviewer selection to the catalog maintainers. Follow the [catalog submission guide](https://contributors.home-assistant.io/marketplace/guides/catalog/).
