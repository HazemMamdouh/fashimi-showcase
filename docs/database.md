# Database

PostgreSQL 14 or newer. The schema is plain SQL in [`src/fashimi/migrations`](../src/fashimi/migrations), applied in order by a small runner: each file runs in its own transaction, and an advisory lock lets many processes start at once.

```mermaid
erDiagram
    users ||--o| user_personal_information : has
    users ||--o{ one_time_tokens : "is emailed"
    users ||--o{ user_subscriptions : "is on"
    plan_tiers ||--o{ user_subscriptions : prices
    users ||--o{ user_limits : "spends monthly"
    users ||--o{ closet_items : owns
    closet_items ||--o| archive_closet_items : "moves to"
    size_charts ||..o{ user_personal_information : "gives centimetres to"
    users ||--o{ user_try_ons : wears
    user_try_ons ||--o| archive_try_ons : "moves to"
    users ||--o{ jobs : "waits for"
    users ||--o{ chat_sessions : opens
    chat_sessions ||--o{ chat_messages : contains
    users ||--o| persona_information : "is described by"
    users ||--o{ recommendations : receives
    dashboard_roles ||--o{ admin_users : grants
    dashboard_roles ||--o{ role_permissions : includes
    admin_users ||--o{ admin_audit_log : "is recorded in"
```

## Design notes

**Quotas are functions.** `consume_quota` opens the month on first use, with the limits of the current plan, so there is no monthly cron job. The check and the increment are one `UPDATE`. `refund_quota` takes the month as an argument: a render that starts on 31 January and fails on 1 February gives January its unit back.

**Try-ons are cached by a unique index.** `items_used` is stored sorted, so the same garments always compare equal. The index covers user, avatar, garments and pose for every look that has not failed. Two racing requests cannot both insert. The loser rolls back, quota included, and returns the winner's look. The avatar is part of the key, because a new avatar makes old renders wrong.

**Sizes are data.** `size_charts` maps every label of three size systems to centimetres. `body_measurements(user_id)` resolves one body from tape, label or estimate, and says which it used. The same body comes out of UK 12, EU 40 and US 8, and a test checks it.

**Vectors live in a plain column.** A closet holds a few hundred garments, so `real[512]` and a dot product in SQL answer "similar garments" without an extension. `pgvector` would be the next step for a shared catalogue.

**One active look, one active chat, one avatar in flight.** Each is a partial unique index. The application cannot get into the wrong state, even with a bug.

**Archive tables.** Archiving moves the row in one statement, `WITH moved AS (DELETE ... RETURNING *) INSERT ...`. The hot tables stay small, and the closet and history queries need no `WHERE NOT archived`.

**One table for emailed links.** Email confirmation, password reset, email change and account recovery share `one_time_tokens`. Redeeming is an `UPDATE ... WHERE consumed_at IS NULL RETURNING`, so a link works once even when it is clicked twice at the same moment.

**Deletion.** Every user table has `ON DELETE CASCADE`. After the seven-day grace period, one `DELETE FROM users` removes everything, and the job then removes the files.

## Weekly retention

The dashboard asks which share of each week's new users came back in later weeks. The query is in [`admin.py`](../src/fashimi/services/admin.py). Two details matter: users are counted once per week, however active they are, and a week that is not over yet is `NULL` rather than zero, so recent cohorts do not look worse than they are.
