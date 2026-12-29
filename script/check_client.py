"""Check the shared Grok sign-in and Responses settings against a client checkout."""

import argparse
from pathlib import Path
from runpy import run_path

COMMON_SETTINGS = (
    "AUTHORIZE_URL",
    "TOKEN_URL",
    "USERINFO_URL",
    "DEVICE_CODE_URL",
    "API_BASE_URL",
    "GROK_CLI_OAUTH_CLIENT_ID",
    "GROK_BUILD_COMPATIBILITY_VERSION",
    "GROK_OAUTH_REQUEST_HEADERS",
    "GROK_CLI_REQUEST_HEADERS",
    "OAUTH_SCOPES",
    "OAUTH_REFERRER",
    "DEVICE_CODE_GRANT",
    "HTTP_TIMEOUT",
    "MODEL_CATALOG_TIMEOUT",
    "RESPONSE_TIMEOUT",
    "SDK_MAX_RETRIES",
)


def settings(path: Path) -> dict[str, object]:
    """Load only the constants module from a trusted local checkout."""
    namespace = run_path(str(path))
    # Each client should identify itself separately.
    del namespace["GROK_CLI_REQUEST_HEADERS"]["User-Agent"]
    return {key: namespace[key] for key in COMMON_SETTINGS}


def main() -> None:
    """Report changed settings by name without printing header values."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path, help="Trusted spacexai-client repository")
    args = parser.parse_args()
    integration = Path(__file__).resolve().parents[1] / "custom_components/spacexsi"
    embedded = settings(integration / "_client/const.py")
    library = settings(args.client / "src/spacexai_subscription_client/const.py")
    changed = [key for key in COMMON_SETTINGS if embedded[key] != library[key]]
    if changed:
        raise SystemExit(f"Review differences in {', '.join(changed)}")
    print(f"All {len(COMMON_SETTINGS)} shared settings match.")


if __name__ == "__main__":
    main()
