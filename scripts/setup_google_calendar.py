"""One-time interactive Google Calendar OAuth setup for Bean.

Run this once on a machine with a browser (typically your Mac during dev;
you can also run it directly on the Windows box). It opens a consent screen,
and on approval writes secrets/google_token.json, which Bean then uses
(and auto-refreshes) at runtime without any further interaction.

Usage:
    uv run python scripts/setup_google_calendar.py

Prerequisites: a Google Cloud project with the Calendar API enabled and an
OAuth client ID of type "Desktop app", downloaded and saved to
secrets/google_credentials.json. See README.md for the full walkthrough.
"""

from google_auth_oauthlib.flow import InstalledAppFlow

from app.config import GOOGLE_CREDENTIALS_PATH, GOOGLE_TOKEN_PATH, SECRETS_DIR
from app.integrations.calendar import SCOPES


def main() -> None:
    if not GOOGLE_CREDENTIALS_PATH.exists():
        raise SystemExit(
            f"Missing {GOOGLE_CREDENTIALS_PATH}. Download an OAuth 'Desktop app' "
            "client secret from the Google Cloud Console and save it there first."
        )

    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    flow = InstalledAppFlow.from_client_secrets_file(str(GOOGLE_CREDENTIALS_PATH), SCOPES)
    creds = flow.run_local_server(port=0)
    GOOGLE_TOKEN_PATH.write_text(creds.to_json())
    print(f"Saved {GOOGLE_TOKEN_PATH}. Bean can now read your calendar (read-only).")


if __name__ == "__main__":
    main()
