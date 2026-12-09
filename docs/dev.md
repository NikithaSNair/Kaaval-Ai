# Development

Copy `backend/.env.example` to `.env` at the repository root and set a local
`POSTGRES_PASSWORD` before starting the stack. Run these commands from the
repository root unless a command changes directories:

1. Run the stack: `docker compose up --build -d`
2. Apply migrations: `docker compose exec api alembic upgrade head`
3. Create a migration after changing models: `docker compose exec api alembic revision --autogenerate -m "describe change"`
4. Run tests: `cd backend && python -m unittest discover -s tests`
