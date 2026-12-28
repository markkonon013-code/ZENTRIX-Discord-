# ZENTRIX VK Manager

ZENTRIX is a VK community and chat-management bot. The active application is VK-only; Discord-specific code has been removed.
Mini App и отдельная веб-авторизация не используются: регистрация и управление выполняются непосредственно в VK-боте.

## Features

- VK Bots Long Poll integration with automatic reconnect and duplicate-event protection.
- Chat onboarding: when ZENTRIX is added to a conversation, it posts setup instructions asking an administrator to grant it chat-admin rights.
- New-member greeting when a person is added to a conversation.
- AutoMod detection: flood, repeated messages, links, excessive caps and custom blocked words.
- Configurable AntiRaid join-spike detection with per-chat threshold and time window; alerts are rate-limited and logged, with no automatic removals.
- Per-chat AutoMod, link-filter and caps-filter toggles.
- User activity statistics, personal profile, activity leaderboard and activity ranks.
- Warning system with history, clearing and user appeals.
- Temporary and permanent conversation bans with automatic re-entry checks.
- Appeal queue for moderators; accepted appeals revoke the linked warning.
- ZENTRIX support center: `/report` creates a ticket, staff can reply, users can add details, view history and rate closed responses; VIP tickets are marked and sorted first.
- VK Donut subscription foundation: persistent VIP / PRIME / ULTIMATE entitlements, profile badges, `/vip` status card, mapped level IDs and expiry enforcement.
- SQLite storage for chat settings, activity, warnings, ticket messages and ratings, chat rules, nicknames and audit events.
- Per-chat rules management, local ZENTRIX nicknames, settings overview and protected audit-log command.
- Six-level per-chat role hierarchy with priorities 0–100; owner priority 100 is read-only and cannot be assigned or changed by bot commands.
- Per-chat custom roles with priorities 1–99, explicit permission lists, per-conversation storage and hierarchy-checked assignment; owner priority 100 remains immutable.
- Conversation-admin checks for management commands.
- Password-protected, read-only web dashboard at `/dashboard` with chat metrics, AutoMod status, top users and recent audit events.
- FastAPI `/health` endpoint for hosting checks.
- AntiNuke protection for rapid destructive moderation and role-change bursts.
- Persistent in-bot notification center and explicitly created, integrity-checked SQLite backups.
- Unified game economy: starting balance `1 500 000`, adjustment history, atomic user-to-user transfers, explicit admin balance resets, transaction notifications and idempotent ledger references.

AutoMod currently detects violations and posts a notice; it does not automatically delete messages or kick users. This avoids destructive actions caused by false positives.

## Global system roles

ZENTRIX includes 56 predefined global roles in seven departments: project leadership, moderation, support, technical, community, chat control and special statuses. These roles are separate from the six-level-per-chat hierarchy and apply across the project.

- `ZENTRIX_OWNER_IDS` bootstraps the listed VK IDs as Developers on startup.
- Developers have full access and are the only role allowed to grant or revoke the three highest roles: Developer, System Director and System Administrator.
- System Administrators can manage the remaining global role assignments.
- Regular roles grant only their documented permissions; for example, Support Agent can work with support requests but does not receive moderation powers.
- Assignments are stored in the same SQLite database as the bot data.

Commands:
- `/sysroles` — list the six role departments, eight roles per page.
- `/sysroles 2` — open a selected department.
- `/myroles` — show your global roles.
- `/sysrole grant VK_ID role_key` — assign a role.
- `/sysrole revoke VK_ID role_key` — revoke a role.
- `/dept` — list the seven system departments.
- `/dept info NUMBER` — show a department's positions and assigned staff count.
- `/dept members NUMBER` — show the department roster (department staff and authorized analytics/role managers only).
- `/dept stats` — show unique staff and role-assignment counts per department (requires `analytics.view` or `system_roles.manage`).
- `/dept assign VK_ID role_key` / `/dept remove VK_ID role_key` — shortcuts for assigning or revoking a predefined department role; existing role delegation and permission checks still apply.
- `/dept appoint VK_ID ROLE_KEY` — formal appointment with a personnel-history entry.
- `/dept promote VK_ID ROLE_KEY` — replace the employee's position within their current department.
- `/dept transfer VK_ID ROLE_KEY` — move the employee to another department, replacing previous department positions.
- `/dept dismiss VK_ID [reason]` — remove department positions while retaining special user statuses.
- `/dept history VK_ID` — show personnel changes; self-history is visible to the employee, other records require analytics/role-management permission.
- Personnel operations are atomic, retain existing role-delegation checks and are stored in a persistent personnel-history table.
- `/duty start [comment]` / `/duty stop` — start and finish a persistent department shift; only assigned department staff can start a shift, and each user can have only one active shift.
- `/duty status [VK_ID]` — view your active shift; viewing another user's shift requires `analytics.view`.
- `/duty list` — list active department shifts (requires `analytics.view`, `system_roles.manage` or `*`).

Role keys are shown by `/sysroles`. The catalog is fixed in code; assignments are stored in the database.

### Department: chat control

The chat-control department is separate from user support. Its permissions are limited to reviewing and managing conversation onboarding:

- `chat_review.view` — view the connection-review queue.
- `chat_review.check` — inspect available conversation metadata and bot permissions.
- `chat_review.activate` — mark a connection as checked and approved.
- `chat_review.suspend` — suspend ZENTRIX service in a conversation without removing the bot.
- `chat_review.manage` — department-level management.

The eight roles range from trainee (read-only) to department lead. Suspension is a reversible ZENTRIX status change; it does not automatically remove the bot from a VK conversation.

## User registration

- New users register once in the community's private messages by sending `/start` (or pressing the **Начать** button).
- When an unregistered person writes in a conversation, ZENTRIX posts a registration reminder with a link to the community's private messages. Reminders are rate-limited to one per conversation per user every 24 hours.
- Until registration, bot commands and features are unavailable to that user in conversations. Ordinary messages between participants are not blocked or deleted.
- VK does not allow a community to initiate a private conversation with a user who has not opened it, so the user must follow the link and send the start message themselves.
- Users already present in the legacy ZENTRIX database are migrated as registered; they do not need to repeat registration.
- Registration is keyed by VK ID and does not require a password or additional personal information.

## Commands

Commands accept `/`, `!`, `+` or `-` prefixes.

### Everyone

| Command | Purpose |
|---|---|
| `/help` | Show commands |
| `/ping` | Check bot response |
| `/me` or `/stats` | View your activity |
| `/stats ID` | View another participant's activity |
| `/top` | Show the most active participants |
| `/active` | Show participants active in the last 24 hours |
| `/inactive [days]` | List tracked users with no activity in the selected period |
| `/chatstats` | Show conversation activity summary |
| `/report text` | Create a ZENTRIX support ticket |
| `/ticket ID` | View your ticket history and staff replies |
| `/ticketmsg ID text` | Add a message to your open ticket |
| `/ticketrate ID 1-5` | Rate a closed ticket (author only) |
| `/support inbox` | Show the shared support queue (staff) |
| `/support take ID` | Claim an unassigned ticket |
| `/support release ID` | Release your own ticket assignment |
| `/support escalate ID reason` | Escalate an open ticket with a recorded reason |
| `/support quality` | Show aggregate customer-rating metrics |
| `/rules` | Show conversation rules |
| `/settings` | Show protection settings |
| `/antiraid status` or `/raidstatus` | Show AntiRaid state and current join count |
| `/nick [ID]` | Show a ZENTRIX nickname |
| `/members` | List conversation members |
| `/admins` | List conversation administrators |
| `/who ID` | Show a participant card |
| `/balance [ID]` | Show the unified game balance |
| `/history [ID]` | Show balance transactions |
| `/pay VK_ID amount` | Transfer game currency in private messages; both users must be registered |
| `/givemoney VK_ID amount` | Admin credit/debit with a user notification |
| `/resetbalance VK_ID ПОДТВЕРДИТЬ` | Explicitly confirmed admin balance reset with a notification |
| `/notifications` | Show pending notifications in private messages |

### AntiRaid

- `/antiraid on|off` — enable or disable join-spike detection.
- `/antiraid status` — show current settings and joins in the active time window.
- `/antiraid limit 6` — set the alert threshold (3–30 joins).
- `/antiraid window 30` — set the observation window (10–300 seconds).
- `/raidstatus` — shortcut for status.

AntiRaid is disabled by default. When enabled, it posts a rate-limited alert after the threshold is reached and records the event in the audit log. It does not automatically kick or ban newly joined members.

### Custom conversation commands

Conversation administrators and ZENTRIX moderators with `moderation.manage` can create static response commands:
- `/customcmd add welcome Добро пожаловать в беседу!` — create or update a command.
- `/customcmd list` — list commands configured in this conversation.
- `/customcmd remove welcome` — delete a command.
- `/welcome` — run the custom response.

Custom commands are isolated per conversation, stored in SQLite, limited to 30 listed entries and 1,000 characters per response. The placeholders `{user_id}` and `{chat_id}` are supported. System command names cannot be overridden. Responses are plain text; no code or expressions are executed.

### Conversation administrators

| Command | Purpose |
|---|---|
| `/automod on\|off` | Toggle AutoMod |
| `/links on\|off` | Toggle link detection |
| `/caps on\|off` | Toggle caps detection |
| `/badword add\|remove word` | Manage blocked words |
| `/warn ID reason` | Issue a warning |
| `/warnings ID` | View warnings |
| `/clearwarn ID` | Clear warnings |
| `/tickets` | List open support tickets |
| `/ticketclose ID` | Close a ticket |
| `/setrules text` / `/delrules` | Set or clear conversation rules |
| `/setnick ID nickname` / `/delnick ID` | Manage local nicknames |
| `/audit` | View recent moderation and settings actions |
| `/kick ID [reason]` | Remove a member from the conversation |
| `/ban ID [duration] reason` | Ban a member and block automatic re-entry; duration examples: `30m`, `2h`, `7d`, `2w` |
| `/unban ID` | Remove an active conversation ban |
| `/bans` | List active conversation bans |
| `/roles [ID]` | Show conversation role hierarchy, custom roles or a member's role |
| `/role create key "Name" priority permissions` | Create a custom role; permissions are comma-separated, use `-` for none |
| `/role delete key` | Delete a custom role when it is no longer assigned |
| `/role set ID role` / `/role remove ID` | Assign or reset a built-in or custom per-chat role with priority checks |
| `/appeal WARNING_ID explanation` | Appeal one of your warnings |
| `/appeals` | Review the open appeal queue |
| `/appealaccept ID` / `/appealreject ID note` | Decide an appeal; accepted appeals remove the linked warning |
| `/modreview queue` | Combined moderation queue for appeals and AutoMod detections |
| `/modreview appeals` | Review pending appeals (appeals staff) |
| `/modreview spam` | Inspect recent AutoMod detections (anti-spam staff) |
| `/modreview member VK_ID` | Review warnings, active ban and permitted AutoMod history |
| `/modreview stats` | Moderation summary for the last 24 hours |
| `/modreview workload` | Staff moderation activity for the last 7 days |

The specialized `/support` workflow is private-message-only. Queue access requires `support.view`; claiming, releasing and escalating tickets require `support.reply`; quality metrics require `support.manage` or `analytics.view`. Ticket assignments are exclusive, escalation reasons are retained, and escalated tickets sort ahead of the regular queue. Ticket replies require the global `support.reply` permission or conversation administrator rights. Ticket closure requires `support.manage` or conversation administrator rights. Ticket history is visible to the ticket author and authorized support staff. Management commands require the sender to be an administrator/owner of the conversation or to hold the matching global ZENTRIX permission. The `/audit` command also accepts the global `auditor` role. As an optional override, trusted numeric VK user IDs can be listed in `VK_ADMIN_IDS`.

## Staff recruitment from VK discussions

The recruitment funnel listens for VK Callback API `board_post_new` events on two configured topics:

- `TOPIC_ID_SUPPORT` — technical support applicants.
- `TOPIC_ID_CHATS` — conversation-control applicants.

The bot sends a private invitation, then collects age, time zone and moderation/support experience. Applicants complete a five-question department-specific test using VK text-keyboard buttons. A score of at least 4/5 moves the application to the curator review chat.

Only users with the matching global permission can decide applications:
- `support.manage` — support department.
- `chat_review.manage` — conversation-control department.

Accepting an application assigns `support_agent` or `activation_agent`. Decisions are atomic, logged and cannot be applied twice. The applicant receives a private result message. The FSM and applications are stored in the configured SQLite database.

If VK rejects the initial private message with error 901, ZENTRIX posts instructions in the originating discussion. The applicant must open the community's private messages and send a message, then post a new comment (for example, “Повторить”) in the discussion to trigger another invitation.

Configure a VK Callback API server for `board_post_new` at `/vk/recruitment/callback`. This is separate from the Donut callback endpoint. The community must have permission to send messages and create comments in the configured discussions.

## Requirements

- Python 3.11+
- VK community access token with permission to receive community messages.
- Community messages enabled.
- Bots Long Poll enabled with the `message_new` event.
- The community must be allowed to be added to conversations.

## Environment variables

Set these in the private Environment settings of the hosting provider. Never put real tokens in GitHub or chat messages.

| Variable | Required | Description |
|---|---:|---|
| `VK_GROUP_TOKEN` | Yes | Private community access token |
| `VK_GROUP_ID` | Yes | Numeric community ID, without a leading minus |
| `VK_API_VERSION` | No | VK API version; default `5.199` |
| `VK_ADMIN_IDS` | No | Comma-separated trusted VK user IDs for conversation administration |
| `ZENTRIX_OWNER_IDS` | No | Comma-separated VK user IDs bootstrapped as global Developers |
| `VK_DONUT_LEVEL_VIP` | No | VK Donut level ID mapped to VIP |
| `VK_DONUT_LEVEL_PRIME` | No | VK Donut level ID mapped to PRIME |
| `VK_DONUT_LEVEL_ULTIMATE` | No | VK Donut level ID mapped to ULTIMATE / SPONSOR |
| `VK_DONUT_URL` | No | Public VK Donut subscription page URL shown by `/vip` |
| `VK_DONUT_CALLBACK_SECRET` | For callbacks | Secret configured in the VK Callback API server settings |
| `VK_DONUT_CONFIRMATION` | For callbacks | Confirmation string configured for the Donut callback server |
| `VK_RECRUITMENT_CALLBACK_SECRET` | For recruitment | Secret configured for the recruitment Callback API server |
| `VK_RECRUITMENT_CONFIRMATION` | For recruitment | Confirmation string configured for the recruitment callback server |
| `TOPIC_ID_SUPPORT` | For recruitment | Numeric ID of the technical-support discussion topic |
| `TOPIC_ID_CHATS` | For recruitment | Numeric ID of the conversation-control discussion topic |
| `RECRUITMENT_CURATORS_PEER_ID` | For recruitment | Private VK conversation peer ID for curator reviews |
| `SUPPORT_PEER_ID` | For support delivery | Peer ID of the dedicated technical-support conversation; if omitted, ZENTRIX looks for a registered service chat titled «Техническая поддержка» |
| `DATABASE_PATH` | No | SQLite file path; default `data/zentrix.sqlite3` |
| `DASHBOARD_USERNAME` | No | HTTP Basic username for the dashboard |
| `DASHBOARD_PASSWORD` | No | HTTP Basic password for the dashboard |
| `LOG_LEVEL` | No | Logging level |

## Render deployment

1. Open the existing Render Web Service.
2. Open **Environment** and check `VK_GROUP_TOKEN` and `VK_GROUP_ID`.
3. Optionally set `VK_ADMIN_IDS` to trusted numeric user IDs.
4. Save and allow Render to deploy.
5. Check `/health`; a configured bot should report `vk_bot_configured: true` and `vk_bot_running: true`.

Configure one VK Callback API server for Donut events at `/vk/donut/callback` and a separate server for `board_post_new` at `/vk/recruitment/callback`; set the corresponding secret and confirmation values in Render. For recruitment, subscribe to `board_post_new` and enter the two discussion topic IDs plus the curator conversation peer ID. Map the numeric Donut level IDs with the three `VK_DONUT_LEVEL_*` variables. The `/vip` command displays the current account entitlement. Cancellation does not revoke access immediately; the expired event or stored expiry timestamp ends the entitlement.

Open `/dashboard` after setting both dashboard credentials. The page uses HTTP Basic authentication and only displays read-only information; bot settings are changed with chat commands.

The service blueprint retains its current Render service name to avoid creating a second service.

### Operator commands

The following operational commands are available only to configured project owners in private messages:

- `/givemoney VK_ID сумма` — adjust a game balance; negative amounts debit the account.
- `/backup` and `/backups` — create/verify and list SQLite snapshots. Backups are stored separately under `backups/`; no restore is performed automatically. PostgreSQL backups must use the provider's backup facilities.
- `/notify VK_ID "заголовок" текст` — queue a personal notification; the user reads it with `/notifications`.
- `/sysinfo` — inspect process uptime, VK API reachability and host resource metrics.

### Storage note

SQLite is included and requires no additional service. Render Free web-service files are not guaranteed to survive restarts or redeploys, so chat settings, statistics, warnings and tickets may reset after the instance is replaced. The bot itself does not require additional paid hosting to start.

## EthioDeploy: separate Web Service and Worker

For a split deployment, use the same repository and the same `main` branch for both services.

### Web Service
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Set `ZENTRIX_RUN_BOT=false` so this process serves HTTP and VK Callback API without starting a second Long Poll loop.

### Worker
- Build command: `pip install -r requirements.txt`
- Start command: `python worker.py`
- Set `ZENTRIX_WORKER_ENABLED=true`. The Worker intentionally exits without starting Long Poll unless this variable is enabled.

### Shared configuration
Both services must use the exact same existing PostgreSQL `DATABASE_URL`, plus the same `VK_GROUP_TOKEN`, `VK_GROUP_ID`, and any other variables required by modules they run. Do not use separate SQLite files or a new empty database. Keep Callback API secrets and confirmation values on the Web Service. Run only one Worker instance. Do not enable Long Poll on both services.

## Run locally

```bash
python -m pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Set environment variables before starting the process.

## Project structure

```
.
├── main.py
├── vk_bot/
│   ├── __init__.py
│   ├── antinuke.py
│   ├── backup.py
│   ├── economy.py
│   ├── features.py
│   ├── notifications.py
│   └── longpoll.py
├── tests/
│   ├── test_vk_bot.py
│   └── test_features.py
├── requirements.txt
└── render.yaml
```
