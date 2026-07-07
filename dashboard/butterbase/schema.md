# Butterbase schema (app_zlw3bkap4om3)

Create these tables in the Butterbase dashboard (us-west-2). Access rules: a user
may read/write only rows where `user_id` = their auth id; the Stripe webhook uses
a server key to credit balances.

## profiles
| column      | type      | notes                         |
|-------------|-----------|-------------------------------|
| user_id     | uuid PK   | = auth user id                |
| email       | text      |                               |
| created_at  | timestamp | default now()                 |

## credits
| column      | type      | notes                         |
|-------------|-----------|-------------------------------|
| user_id     | uuid PK   | = auth user id                |
| balance     | int       | default 0 (credits available) |
| updated_at  | timestamp | default now()                 |

## runs
| column      | type      | notes                                    |
|-------------|-----------|------------------------------------------|
| id          | uuid PK   | default gen                              |
| user_id     | uuid      | owner                                    |
| task_id     | text      | which eval task                          |
| status      | text      | queued \| running \| finished \| failed  |
| cost        | int       | credits spent                            |
| created_at  | timestamp | default now()                            |

## transactions
| column             | type      | notes                              |
|--------------------|-----------|------------------------------------|
| id                 | uuid PK   | default gen                        |
| user_id            | uuid      | owner                              |
| amount_usd         | numeric   | paid                               |
| credits            | int       | credits granted                    |
| stripe_session_id  | text      | idempotency key (unique)           |
| status             | text      | pending \| paid                    |
| created_at         | timestamp | default now()                      |

Credit packs (map Stripe price -> credits) live in `lib/credit-packs.ts`.
