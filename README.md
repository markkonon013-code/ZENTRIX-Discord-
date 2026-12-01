# ZENTRIX Discord

Discord bot for team recruitment and candidate review.

## Implemented

- `/ping` checks bot availability.
- `/apply` opens an application form.
- Applications are saved in SQLite.
- Staff can approve or reject applications with buttons.
- Only server administrators or members with **Manage Server** can review.
- An optional Discord role is granted after approval.
- Pending review buttons are restored after bot restart.
- The applicant receives a private result notification when possible.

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
| `DATABASE_PATH` | No | SQLite file path; defaults to `./data/zentrix.sqlite3`. |
| `LOG_LEVEL` | No | Logging level; defaults to `INFO`. |

The bot's highest role must be above the role it assigns. If `APPROVED_ROLE_ID` is empty or `0`, approval is recorded without assigning a role.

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

SQLite must be stored on persistent storage in production. A temporary filesystem can be erased during redeploys. The FastAPI service in `main.py` is separate and does not need the Discord token.

## Next stages

- Position-specific tests with timer and pass score.
- Candidate history and staff audit log.
- Private administration panel and API.
- PostgreSQL support for production.
