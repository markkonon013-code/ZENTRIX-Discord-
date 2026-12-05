# ZENTRIX VK Bot

ZENTRIX is now a VK-community bot. The Discord bot, Discord-specific modules, Discord dashboard, and their database/authentication code have been removed from the active application.

## Features

- VK Bots Long Poll API integration
- `начать` / `/start` — welcome message
- `помощь` / `/help` — command list
- `ping` / `/ping` — bot health reply
- Unknown messages are ignored
- Automatic Long Poll reconnection after temporary API/network errors
- Duplicate event protection for recently processed messages
- FastAPI health endpoint for hosting checks

## Requirements

- Python 3.11+
- VK community access token with the **Messages from the community** permission
- Messages enabled in the VK community
- Bots Long Poll enabled, with the `message_new` event

## Environment variables

Set these in the hosting provider's private Environment settings:

| Variable | Required | Description |
|---|---:|---|
| `VK_GROUP_TOKEN` | Yes | Private community access token. Never commit or share it. |
| `VK_GROUP_ID` | Yes | Numeric community ID, without a leading minus sign. |
| `VK_API_VERSION` | No | VK API version; defaults to `5.199`. |
| `LOG_LEVEL` | No | Logging level; defaults to the Python logging default. |

Do not put real access tokens in GitHub, source files, screenshots, or chat messages.

## Deploy on Render

The repository includes a Render Blueprint in `render.yaml`.

1. Open the existing Render Web Service.
2. Open **Environment**.
3. Add `VK_GROUP_TOKEN` and `VK_GROUP_ID`; keep their values private.
4. Save the changes and allow Render to deploy.
5. Open `/health` on the service URL.

A healthy configured service should report `vk_bot_configured: true` and `vk_bot_running: true`.

The current Blueprint service name is retained to avoid accidentally creating a second Render service during synchronization. It can be renamed separately in Render after confirming the deployment.

## Run locally

```bash
python -m pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Set the environment variables before starting the process.

## Project structure

```
.
├── main.py
├── vk_bot/
│   ├── __init__.py
│   └── longpoll.py
├── tests/
│   └── test_vk_bot.py
├── requirements.txt
└── render.yaml
```

## Hosting note

Render Free Web Services can spin down after a period without inbound HTTP traffic. This can interrupt Long Poll processing until the service wakes again. Free hosting is therefore not guaranteed to provide uninterrupted 24/7 bot availability.
