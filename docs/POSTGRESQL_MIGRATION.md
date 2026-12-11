# PostgreSQL storage migration

## Current state

All active storage modules now support PostgreSQL through `DATABASE_URL`, while retaining SQLite for local development. Do not deploy or merge the PostgreSQL storage branch into production until the existing SQLite data has been imported and verified; if `DATABASE_URL` is present, the new code selects PostgreSQL.

The following modules open SQLite connections directly:

| Module | Responsibility | Current connection |
|---|---|---|
| `vk_bot/features.py` | Main community store: chat settings, activity, moderation, tickets, roles and audit data | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/economy.py` | Global balances, work cooldowns, oil rigs, businesses, vehicles and transactions | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/antiraid.py` | AntiRaid state | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/ceo_admin.py` | Project administration data | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/promo_codes.py` | Promo-code storage and redemption | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/recruitment.py` | Recruitment applications and test progress | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/service_chats.py` | Chat connection/review state | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/subscriptions.py` | Subscription entitlements | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/system_roles.py` | Global system-role assignments | Shared SQLite/PostgreSQL connection layer |
| `vk_bot/schema_v2.py` | Core schema migration | Backend-neutral connection interface |

Several stores receive the same file path, but they still manage their own schemas and SQL. A PostgreSQL rollout must cover all of them, not only the economy.

## Migration requirements

1. Introduce one database configuration and connection layer. When `DATABASE_URL` is present, PostgreSQL must be selected explicitly; otherwise local development may continue to use SQLite during the transition.
2. Port every store and schema migration to a shared database interface. Do not silently fall back to SQLite when a configured PostgreSQL connection fails.
3. Preserve global economy identity by VK user ID, independent of conversation ID.
4. Preserve transaction boundaries for balance changes, purchases, cooldowns, role assignment and ticket/recruitment decisions. Use row-level locking or atomic conditional updates where concurrent requests could otherwise double-spend or duplicate an action.
5. Add PostgreSQL schema migrations and a one-time SQLite import path. The import must be repeatable or safely reject duplicate imports, and must preserve primary keys, timestamps, balances, ownership and history.
6. Add integration tests against a real PostgreSQL service in CI, while retaining SQLite unit tests for local development.
7. Add startup/health checks that report the selected database backend without exposing credentials.

## Implementation progress

- [x] Add `vk_bot/database.py` with explicit backend selection and a fail-closed PostgreSQL connection path.
- [x] Add the `psycopg` driver dependency.
- [x] Add a PostgreSQL 16 service to GitHub Actions and a connection smoke test.
- [x] Port subscription entitlements and callback-event idempotency to PostgreSQL; integration-tested against PostgreSQL in CI.
- [x] Port global system-role assignments and permission checks to PostgreSQL; retain SQLite regression tests and add PostgreSQL integration coverage.
- [x] Port the main CommunityStore and core schema migration; add PostgreSQL integration tests for activity, moderation, tickets, appeals, registration and atomic registration reminders.
- [x] Port global economy accounts, work cooldowns, oil rigs, businesses, vehicles and transaction history to the shared connection layer; serialize PostgreSQL economy transactions and add PostgreSQL integration tests.
- [x] Port CEO administration, promo codes, recruitment and service-chat storage; add PostgreSQL integration coverage.
- [x] Implement and CI-test the SQLite import utility, dry-run rollback, conflict detection, row-count checks and identity-sequence repair.

The shared connection layer now backs the main CommunityStore, subscription entitlements, global system-role assignments, global economy, AntiRaid, CEO administration, promo codes, recruitment and service-chat administration, with PostgreSQL integration coverage. PostgreSQL economy operations use a transaction-scoped advisory lock to serialize balance, cooldown, purchase and passive-income changes across bot processes. The economy schema uses 64-bit integer columns for VK IDs and balances. All active storage modules are now ported; SQLite data import and production verification remain. CommunityStore's and economy's SQLite local/test behavior remains supported. Production must remain on SQLite until the real SQLite backup is imported, application-level parity checks pass and a backup/restore rehearsal is complete.

## SQLite import utility

The importer initializes the PostgreSQL schemas, copies every application table in one transaction, preserves primary keys, checks existing primary-key rows for exact equality, and advances identity sequences. Any ambiguous or conflicting row aborts the import. A SHA-256 ledger prevents importing the same source file twice.

First make a verified backup of the SQLite database and run a dry-run against a fresh PostgreSQL database:

```bash
DATABASE_URL='postgresql://…' python -m scripts.import_sqlite_to_postgres --source /path/to/zentrix.sqlite3 --dry-run
```

Review the JSON table counts. Only after the dry-run and backup are approved, run the same command without `--dry-run`. Keep the SQLite backup unchanged until application-level checks and row-count comparisons are complete.

## Safe rollout order

- Phase 1: shared connection/configuration layer and PostgreSQL CI service.
- Phase 2: port the main community store and its schema. (Completed.)
- Phase 3: port economy, including concurrency-safe purchase and income operations.
- Phase 4: port the remaining service-chat store. (Completed.)
- Phase 5: SQLite-to-PostgreSQL import utility, parity tests and operational documentation. (Implemented and CI-tested.)
- Phase 6: enable `DATABASE_URL` in Render only after all integration tests pass and a backup/import rehearsal succeeds.

## Safety rule

Do not enable PostgreSQL in production while any active module still writes to SQLite. Do not delete the old SQLite file or database until a verified backup and row-count/data-integrity comparison are complete.
