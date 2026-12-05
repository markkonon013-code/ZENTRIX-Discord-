# ZENTRIX Discord

Discord bot and private owner dashboard for the project's single connected server. The dashboard uses HTTP Basic Auth and does not expose a public server-admin login.

## Implemented

- `/ping` checks bot availability.
- `/modules` opens an interactive per-server module panel for administrators.
- `/setup` creates or reuses the full role catalog from the Telegram project panel, department categories and private work channels, the application review channel, and ticket panel.
- `/warn` and `/warnings` manage persistent warning records.
- `/timeout` and `/untimeout` apply or remove Discord timeouts.
- `/kick` and `/ban` provide server moderation actions with role-hierarchy checks.
- Moderation actions are recorded in the audit log.
- `/apply` opens an application form; it can be disabled from `/modules`.
- Applications are saved in PostgreSQL (or local SQLite during development) and sent to a staff review channel.
- Staff can approve or reject applications with buttons.
- Only server administrators or members with **Manage Server** can review.
- An optional Discord role is granted after approval.
- Pending application review buttons are restored after bot restart.
- `/test_send` sends a role-specific multiple-choice test to a candidate by DM; the testing module can be disabled from `/modules`.
- `/test_result` displays the candidate's latest test result to staff.
- Tests have a 15-minute time limit and a 70% passing threshold.
- Answers and attempt results are stored in PostgreSQL (or local SQLite during development).
- `/candidate_history` shows a candidate's application and test history to staff.
- `/audit_log` shows recent application and testing actions to staff.
- Staff promotion, reprimand, report, leave, and complaint workflows are available through the personnel commands.
- **AutoMod Pro (phase 1):** removes Discord invite links, excessive mentions, and repeated identical messages. Staff with Manage Messages and administrators are exempt.
- **AntiRaid (phase 1):** detects a burst of new member joins and sends an alert; it does not automatically ban members.
- **AntiNuke (phase 1):** detects channel and role deletions through the Discord audit log and alerts staff; it does not automatically restore or delete anything.
- **Notification Center (phase 1):** sends security alerts to a configured server channel.
- **Role Menu (phase 2):** lets members add or remove administrator-approved, non-privileged roles through persistent buttons. Only cosmetic roles with no server permissions or channel-access grants are allowed.
- **Ticket Pro (phase 3):** staff can claim an open ticket; on closure, the bot can export up to the latest 100 messages to a configured staff-only transcript channel.
- **Staff Analytics (phase 4):** tracks daily staff message counts for configured staff roles and displays a seven-day leaderboard.
- **Server Analytics (phase 4):** displays member, bot, channel, role, message, and active-member counts; message totals accumulate while the module is enabled.
- **Custom Commands (phase 5):** administrators can create plain-text `!name` responses; arbitrary code execution and dynamic command evaluation are not supported.
- **Backup System (phase 6):** stores structural snapshots of roles and channels in the database and supports JSON export/download.
- Optional Better Uptime heartbeat reports whether the Discord bot process is alive.

## Module controls

The `/modules` panel stores settings per Discord server in the shared database. Applications and Testing are enabled by default to preserve current workflows. New security modules are disabled by default and must be enabled by an administrator. Tickets remain configurable through `/ticket_setup`. Structural backup creation and export are implemented; restore tooling remains a later stage and is intentionally not automatic.

## Security suite — phase 1

1. Enable **Server Members Intent** and **Message Content Intent** in the Discord Developer Portal under the bot's Privileged Gateway Intents.
2. Invite or edit the bot permissions to include **View Audit Log**, **Manage Messages**, **View Channels**, **Send Messages**, and **Embed Links**. Only grant the permissions needed for the modules you enable.
3. Run `/security_config` and select the notification channel. The default thresholds are 5 mentions and 8 joins within 20 seconds; invite filtering is enabled by default.
4. Open `/modules` and enable **AutoMod Pro**, **AntiRaid**, **AntiNuke**, and **Notification Center** as needed.

AntiRaid uses an in-memory join window, so its counter resets when the bot restarts. AntiNuke currently monitors channel and role deletions only. Both are alert-oriented safeguards: no mass-ban, automatic lockdown, permission stripping, or destructive rollback is performed. AutoMod currently filters invite links, mention spam, and repeated identical messages; it is not a full content moderation classifier.

## Role Menu — phase 2

1. Enable **Role Menu** from `/modules`.
2. Add each approved role with `/role_menu_add`, providing a role and button label.
3. Publish the panel with `/role_menu_publish` and choose a text channel.
4. Members press a role button to receive the role; pressing it again removes the role.

For safety, roles that are managed, above the bot, or grant administrative/moderation permissions cannot be self-assigned. The bot needs **Manage Roles**, and its highest role must be above each selectable role. Removing a role from the configured menu disables old buttons for that role; publish a new panel after changing the menu.

## Ticket Pro — phase 3

1. Run `/ticket_pro_config` and select a private transcript channel. This enables Ticket Pro.
2. New ticket panels include a **Взять в работу** button for the configured staff role and server managers.
3. When a ticket is closed, ZENTRIX exports up to 100 recent messages and attachment links to the transcript channel.

The transcript channel should be private to trusted staff. The bot needs **View Channel**, **Read Message History**, **Send Messages**, and **Attach Files** there. Transcript export is best-effort; the ticket still closes if Discord rejects the export.

## Analytics — phase 4

1. Enable **Staff Analytics** and/or **Server Analytics** in `/modules`.
2. For Staff Analytics, register each staff role with `/staff_analytics_config`.
3. Administrators can use `/staff_analytics` for the seven-day staff message leaderboard and `/server_analytics` for server totals.

Analytics stores message counts only, not message contents. Historical counts begin accumulating after the relevant module is enabled. Staff Analytics is based on the configured role list plus members with Manage Server or Administrator permissions; voice-time tracking is not included in this phase.

## Custom Commands — phase 5

1. Enable **Custom Commands** in `/modules`.
2. Create or update a response with `/custom_command_add`.
3. List commands with `/custom_command_list`; remove one with `/custom_command_remove`.
4. Members invoke a saved response by sending `!name` in a server channel.

Only administrators or members with Manage Server can configure responses. Responses are plain text, capped at 1500 characters, and mentions are suppressed so a saved response cannot mass-ping members. The feature does not execute Python, templates, or arbitrary code.

## Backup System — phase 6

1. Enable **Backup System** in `/modules`.
2. Run `/backup_create` as a server administrator. ZENTRIX stores the snapshot in the database and attaches a JSON export to the ephemeral response.
3. Use `/backup_list` to view recent snapshots and `/backup_export` to download an earlier one again.

Backups include server metadata, roles, channels, channel types, positions, and permission overwrites. They do not include messages, members, bans, integrations, or bot secrets. Managed roles and `@everyone` are excluded. This phase creates and exports snapshots only; it does not automatically modify the server or restore a snapshot.

## Moderation

The moderation module is disabled by default. Enable it from `/modules` after confirming the bot has the required Discord permissions. Commands check the moderator's permission and Discord role hierarchy before acting. Warning records are stored in the shared database; timeout, kick, and ban actions are recorded in the audit log. The bot does not delete message history when banning a member.

## Available starter test profiles

- Помощник
- Модератор
- Администратор

The question bank is an initial template and should be adapted to the server's real rules and staff responsibilities before using it for actual recruitment.

## Requirements

- Python 3.11+
- A Discord application and bot from the Discord Developer Portal.
- OAuth2 scopes: `bot` and `applications.commands`.
- Bot permissions: View Channels, Send Messages, Embed Links, Read Message History, View Audit Log (AntiNuke), Manage Messages (AutoMod), Manage Channels (ticket setup and private ticket creation), Moderate Members, Kick Members, Ban Members, and Manage Roles (required for /setup and optional role assignment). Grant only the permissions needed for enabled modules.
- Privileged Gateway Intents: **Server Members Intent** and **Message Content Intent** must be enabled in the Developer Portal.

## Configuration

Set bot variables in the private bot-host environment and panel variables in the Render API service environment:

| Variable | Required | Description |
|---|---:|---|
| `DISCORD_TOKEN` | Yes | Bot token. Never commit it. |
| `APPLICATION_REVIEW_CHANNEL_ID` | No | Fallback review channel if /setup has not configured a per-server channel. |
| `APPROVED_ROLE_ID` | No | Role granted after approval. |
| `DATABASE_URL` | Yes for hosted services | Render PostgreSQL internal connection URL. Use the same value on both services. |
| `BETTER_UPTIME_HEARTBEAT_URL` | No | Private Better Uptime heartbeat URL for the bot process. |
| `DATABASE_PATH` | No | Local SQLite fallback when `DATABASE_URL` is empty. |
| `LOG_LEVEL` | No | Logging level; defaults to `INFO`. |
| `PANEL_ADMIN_USERNAME` | Yes for panel | Private panel username. |
| `PANEL_ADMIN_PASSWORD` | Yes for panel | Long, unique panel password. Store only as a hosting secret. |
| `ZENTRIX_PANEL_GUILD_ID` | Yes for dashboard | Discord server ID whose modules and records are shown in the owner dashboard. |
| `PANEL_OWNER_DISCORD_ID` | No | Discord owner ID recorded as the actor for dashboard module changes. |
| `VK_GROUP_TOKEN` | No | Private access token for the VK community. Store only in Render Environment; never commit or share it. |
| `VK_GROUP_ID` | No | Numeric ID of the VK community connected to ZENTRIX. |
| `VK_API_VERSION` | No | VK API version; defaults to `5.199`. |

The bot's highest role must be above the role it assigns. Candidates must allow direct messages from server members to receive tests and results.

## Commands

| Command | Access | Purpose |
|---|---|---|
| `/ping` | Everyone | Check bot status. |
| `/apply` | Everyone | Submit a team application when the Applications module is enabled. |
| `/modules` | Administrators / Manage Server | Open the interactive module settings panel. |
| `/security_config` | Administrators / Manage Server | Configure the security notification channel and thresholds. |
| `/role_menu_add`, `/role_menu_remove` | Administrators / Manage Roles | Configure self-service roles. |
| `/role_menu_publish` | Administrators / Manage Roles | Publish the role selection panel. |
| `/ticket_pro_config` | Administrators / Manage Server | Configure the private transcript channel and enable Ticket Pro. |
| `/staff_analytics_config`, `/staff_analytics_role_remove` | Administrators / Manage Server | Configure staff roles included in analytics. |
| `/staff_analytics` | Administrators / Manage Server | View the seven-day staff activity leaderboard. |
| `/server_analytics` | Administrators / Manage Server | View server activity and member totals. |
| `/custom_command_add`, `/custom_command_remove`, `/custom_command_list` | Administrators / Manage Server | Configure and list plain-text custom commands. |
| `/backup_create`, `/backup_list`, `/backup_export` | Server Administrators | Create, list, and export structural server backups. |
| `/setup` | Administrators / Manage Server | Create or reuse the standard server structure. |
| `/warn`, `/warnings` | Manage Messages | Create and review warning records. |
| `/timeout`, `/untimeout` | Moderate Members | Apply or remove a timeout. |
| `/kick` | Kick Members | Remove a member from the server. |
| `/ban` | Ban Members | Ban a member from the server. |
| `/test_send` | Administrators / Manage Server | Send a test when the Testing module is enabled. |
| `/test_result` | Administrators / Manage Server | View the latest test result. |
| `/candidate_history` | Administrators / Manage Server | View a candidate's application and test history. |
| `/audit_log` | Administrators / Manage Server | View recent staff and recruitment events. |
| `/staff_requests` | Administrators / Manage Server | View pending promotion and leave requests. |
| `/staff_promotion_request`, `/staff_promotion_decide` | Administrators / Manage Server | Request and approve a staff role assignment. |
| `/staff_reprimand`, `/staff_reprimands` | Administrators / Manage Server | Record and review staff reprimands. |
| `/staff_report`, `/staff_reports` | Server members / Administrators | Submit and review work reports. |
| `/staff_leave`, `/staff_leave_decide` | Server members / Administrators | Submit and review leave requests. |
| `/staff_complaint`, `/staff_complaints`, `/staff_complaint_close` | Server members / Administrators | Submit, review, and close confidential complaints. |

## VK community bot

The VK integration runs inside the FastAPI service and uses the community Bots Long Poll API. It is optional and starts only when both `VK_GROUP_TOKEN` and `VK_GROUP_ID` are configured.

Initial commands:
- `начать` or `/start` — welcome message.
- `помощь` or `/help` — command list.
- `ping` or `/ping` — bot status reply.

To connect a community:
1. In the VK community, enable **Messages** in community settings.
2. Under **Working with API → Access tokens**, create a community token with only **Messages from the community** permission for this starter bot. Do not grant management, wall, photos, documents, stories, or marketplace access unless a later feature needs it.
3. Under **Working with API → Long Poll API**, enable Long Poll and enable the incoming message event `message_new`.
4. In the Render API service Environment, add `VK_GROUP_TOKEN` and `VK_GROUP_ID`. Do not paste the token into GitHub, chat, or source files. The Blueprint declares these as unsynced variables so the value stays private.
5. Redeploy the API service. Check `/health`; the response includes `vk_bot_running`.

This first stage only answers the listed commands in private community messages. Other messages are ignored rather than receiving automatic canned replies. The bot does not post to the wall or modify community settings.

The VK polling task shares the Render web service process with the API. A Free Web Service can spin down during inactivity; use an always-on host for reliable continuous bot availability.

## Run locally

```bash
python -m pip install -r requirements.txt
python -m bot.main
```

Set environment variables before starting. Never put real tokens, passwords, database URLs, or heartbeat URLs in GitHub.

## Deployment architecture

- **Render Free Web Service:** FastAPI API and private admin panel (`main.py`).
- **Temporary Render test Web Service:** runs the Discord bot and a small `/health` endpoint together (`python -m bot.main`). On the Free plan it may sleep after inactivity, so it is for testing only, not guaranteed 24/7 hosting.
- **Separate always-on bot host:** preferred for production Discord Gateway uptime.
- **Render PostgreSQL:** shared database; the application uses the isolated `zentrix` schema.
- **Better Uptime:** HTTP monitor for the API and a heartbeat for the Discord bot.

The API service does not need the Discord token. The temporary Render bot test service does need `DISCORD_TOKEN` and the bot's other runtime variables in its own Environment settings. Open the private panel at `/admin`; the browser requests the configured Basic Auth credentials. The dashboard provides server overview, module switches, applications, test attempts, and audit records. It is pinned to the single server ID in `ZENTRIX_PANEL_GUILD_ID`; it does not offer guild selection or Discord OAuth login. Module switches update the same `guild_modules` records used by the bot's `/modules` command. Use HTTPS in production. API documentation routes are disabled.

Render Free Web Services can spin down after 15 minutes without inbound traffic, so they are suitable for the API/panel with cold starts, not as the always-on Discord Gateway process. Free Render PostgreSQL databases expire after their stated free period; check the database expiry in the Render dashboard and arrange a migration before that date if the project must keep its data.

## Better Uptime

Set `BETTER_UPTIME_HEARTBEAT_URL` only in the private bot-host environment. The bot sends a heartbeat every 60 seconds after connecting to Discord. Do not commit the heartbeat URL to the repository.

## Known limitations

- The starter question bank is hard-coded in `bot/tests.py`.
- In-progress tests are not resumed after a bot process restart; completed results remain saved.
- AutoMod, AntiRaid, and AntiNuke are first-phase safeguards and require live testing on a private test server before production use.
- Run one bot instance to avoid duplicate Discord Gateway event processing.
- The deployment has not yet passed a live end-to-end test against a real Discord server.

## Next stages

- Implement Role Menu and Ticket Pro.
- Implement Staff Analytics and Server Analytics.
- Implement Custom Commands.
- Implement Backup System with explicit administrator confirmation before restore operations.
- Run automated checks and live Discord testing.

## Ticket setup

1. Invite the bot with the **Manage Channels**, **View Channels**, **Send Messages**, and **Embed Links** permissions.
2. Run `/ticket_setup` in the server. You can optionally select a staff role, an existing category, and a panel channel. If no category is selected, ZENTRIX creates an `ОБРАЩЕНИЯ` category.
3. Members use the **Создать обращение** button. ZENTRIX creates a private channel and prevents a member from opening a second active ticket.
4. The requester or staff can close the ticket. The channel is locked for the requester but retained for staff review; it is not automatically deleted.

Ticket configuration and history are stored in the isolated `zentrix` database schema. The bot must be online for button interactions to work.

## Automatic server setup

Invite ZENTRIX with the Discord OAuth2 scopes `bot` and `applications.commands`. Grant **Manage Channels**, **Manage Roles**, **View Channels**, **Send Messages**, and **Embed Links**. The bot's highest role must be above the roles it creates.

Run `/setup` as a server administrator or a member with **Manage Server**. ZENTRIX creates or reuses the role catalog copied from the Telegram project's panel: project leadership, administration, moderation, community, technical department, QA, Discord, organizations, and support. “Первый заместитель верховного администратора” and “Первый заместитель генерального администратора” are preserved as two distinct positions. The command also creates department categories and work channels, the information/community structure, application review channel, and ticket panel.

Department categories are private to the matching role group and project leadership/administration; the community category is public. The roles are created without elevated permissions. A title such as “администратор” does not automatically grant Discord Administrator rights. Assign roles to trusted people and configure only the permissions they actually need.

The setup command is designed to be repeatable: it reuses matching categories, channels, and roles instead of creating duplicates. It does not delete existing server content. It also stores the application-review channel per server and publishes the ticket panel. Existing staff-category permissions are tightened for the ZENTRIX role catalog and server administrators.

After setup, members can use `/apply` and the ticket button. The setup command does not create the Discord server itself; create a server in Discord and invite the bot first.
