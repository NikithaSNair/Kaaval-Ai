# Development

Copy `backend/.env.example` to `.env` at the repository root and set a local
`POSTGRES_PASSWORD`, `JWT_SECRET`, and (for local development only)
`APP_ENV=development` and `ALLOW_DEMO_AUTH=true` before starting the stack.
Production defaults to `APP_ENV=production` and `ALLOW_DEMO_AUTH=false` (fail-closed).

Run these commands from the repository root unless a command changes directories:

1. Run the stack: `docker compose up --build -d`
2. Apply migrations: `docker compose exec api alembic upgrade head`
3. Create a migration after changing models: `docker compose exec api alembic revision --autogenerate -m "describe change"`
4. Run tests: `cd backend && .venv/bin/python -m pytest tests/ -v`

## Initial Administrator Bootstrap (CLI-Only)

Create the first administrator account explicitly via CLI (prompts interactively
for a password >= 12 chars, refuses to overwrite or add another admin once an
administrator exists, and keeps MFA pending until first TOTP verification):

```bash
cd backend
.venv/bin/python scripts/create_admin.py --email admin@example.org --show-provisioning
```

## Development-Only Demo Officer & Pending TOTP Enrollment

Demo officer login is strictly restricted to `APP_ENV=development` **and**
`ALLOW_DEMO_AUTH=true`. Newly provisioned or reset demo accounts start with
`mfa_enabled=False` (pending first TOTP verification). Re-running without
`--reset` is idempotent and preserves existing credentials.

1. Provision the demo officer (`officer@demo.kaaval.ai` / `DEMO-001`):
   ```bash
   cd backend
   APP_ENV=development ALLOW_DEMO_AUTH=true .venv/bin/python scripts/seed_demo_officer.py
   ```
2. Explicitly display the authenticator provisioning URI/secret in local development:
   ```bash
   cd backend
   APP_ENV=development ALLOW_DEMO_AUTH=true .venv/bin/python scripts/seed_demo_officer.py --show-provisioning
   ```
3. To rotate the demo password or TOTP secret explicitly (resets `mfa_enabled=False`):
   ```bash
   cd backend
   APP_ENV=development ALLOW_DEMO_AUTH=true .venv/bin/python scripts/seed_demo_officer.py --reset --password "<new-dev-password>"
   ```
