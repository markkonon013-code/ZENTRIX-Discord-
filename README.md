# ZENTRIX Discord

Discord bot and private read-only administration panel for team recruitment, applications, candidate tests, and staff review.

## Implemented

- `/ping` checks bot availability.
- `/apply` opens an application form.
- Applications are saved in PostgreSQL (or local SQLite during development) and sent to a staff review channel.
- Staff can approve or reject applications with buttons.
- Only server administrators or members with **Manage Server** can review.
- An optional Discord role is granted after approval.
- Pending application review buttons are restored after bot restart.
- `/test_send` sends a role-specific multiple-choice test to a candidate by DM.
- `/test_result` displays the candidate's latest test result to staff.
- Tests have a 15-minute time limit and a 70% passing threshold.
- Answers and attempt results are stored in PostgreSQL (or local SQLite during development).
- `/candidate_history` shows a candidate's application and test history to staff.
- `/audit_log` shows recent application and testing actions to staff.

## Available starter test profiles

- Помощник
- Модератор
- Администратор

The question bank is an initial template and should be adapted to the server's real rules and staff responsibilities before using it for actual recruitment.

## Requirements

- Python 3.11+
- A Discord application and bot from the Discord Developer Portal.
- OAuth2 scopes: `bot` and `applications.commands`.
- Bot permissions: View Channels, Send Messages, Embed Links, Read Message History, and Manage Roles if automatic role assignment is enabled.

## Configuration

Set these variables in the bot worker environment:

| Variable | Required | Description |
|---|---:|---|
| `DISCORD_TOKEN` | Yes | Bot token. Never commit it. |
| `APPLICATION_REVIEW_CHANNEL_ID` | Yes | Channel where staff review applications. |
| `APPROVED_ROLE_ID` | No | Role granted after approval. |
| `DATABASE_URL` | No | Render PostgreSQL connection URL. If set, PostgreSQL is used. |\n| `DATABASE_PATH` | No | Local SQLite fallback when `DATABASE_URL` is empty. |
| `LOG_LEVEL` | No | Logging level; defaults to `INFO`. |\n| `PANEL_ADMIN_USERNAME` | Yes for panel | Private panel username. |\n| `PANEL_ADMIN_PASSWORD` | Yes for panel | Long, unique panel password. Store only as a hosting secret. |

The bot's highest role must be above the role it assigns. Candidates must allow direct messages from server members to receive tests and results.

## Commands

| Command | Access | Purpose |
|---|---|---|
| `/ping` | Everyone | Check bot status. |
| `/apply` | Everyone | Submit a team application. |
| `/test_send` | Administrators / Manage Server | Send a test to a candidate. |
| `/test_result` | Administrators / Manage Server | View the latest test result. |
| `/candidate_history` | Administrators / Manage Server | View a candidate's application and test history. |
| `/audit_log` | Administrators / Manage Server | View recent staff and recruitment events. |

## Run locally

```bash
python -m pip install -r requirements.txt
python -m bot.main
```

Set environment variables before starting. Never put real tokens or passwords in GitHub.

## Deployment

Run the bot as a separate background process:

```bash
python -m bot.main
```

Set `DATABASE_URL` on both the bot worker and API service to the same Render PostgreSQL **internal** connection URL. The app uses `zentrix_`-prefixed tables to keep its data separate from other projects. Leave the database IP allow list unchanged when using Render's private network. SQLite is only a local-development fallback. A temporary filesystem can be erased during redeploys. The FastAPI service in `main.py` is separate and does not need the Discord token. Open the private panel at `/admin`; the browser requests the configured Basic Auth credentials. Use HTTPS in production. API documentation routes are disabled.

## Known limitations

- The starter question bank is hard-coded in `bot/tests.py`.
- In-progress tests are not resumed after a bot process restart; completed results remain saved.
- PostgreSQL is supported for deployment; local development can use SQLite. Run a single bot worker instance to avoid duplicate Discord event processing.

## Next stages

- Configurable question bank managed from the private admin panel.
- Configurable question bank managed from the private admin panel.
- PostgreSQL support and deployment configuration.
- Automated checks and live Discord testing.
