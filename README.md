# ZENTRIX Discord

A Discord application bot for team recruitment, applications, role-based tests, staff review, and administration.

## Project structure

- `main.py` — FastAPI service entrypoint.
- `bot/main.py` — Discord bot entrypoint and initial `/ping` command.
- `requirements.txt` — Python dependencies.
- `.env.example` — names of required environment variables; never put real secrets here.

## Requirements

- Python 3.11 or newer.
- A Discord application and bot created in the Discord Developer Portal.

## Run the API locally

```bash
python -m pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Open `/health` to check the API health.

## Run the Discord bot locally

Set the `DISCORD_TOKEN` environment variable, then run:

```bash
python -m bot.main
```

Never commit bot tokens, passwords, database credentials, or other secrets. Store production secrets in the hosting provider's environment settings.

## Deployment layout

The intended deployment uses separate processes:

1. **Web Service** — runs the FastAPI application with `uvicorn main:app --host 0.0.0.0 --port $PORT`.
2. **Background Worker** — runs the Discord bot with `python -m bot.main`.

The Discord bot token belongs only in the worker's environment.

## Current status

The initial API and bot skeleton is in place. Recruitment forms, tests, staff review, persistent storage, role assignment, and the administration panel are planned for subsequent stages.
