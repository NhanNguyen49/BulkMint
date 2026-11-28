# Local Development

This guide starts BulkMint from a clean clone. The backend and frontend run as
separate local processes.

## Prerequisites

- Python 3.11 through 3.14
- [uv](https://docs.astral.sh/uv/)
- Node.js 24 or newer
- npm or pnpm
- A Supabase project with the existing `cards` table
- An OpenAI API key

Do not commit populated environment files.

## Backend

From the repository root:

```sh
cd backend
cp .env.example .env
```

Set `OPENAI_API_KEY` in `backend/.env`, then create the environment and install
the locked runtime and development dependencies:

```sh
uv sync --all-groups
```

Start FastAPI on the loopback interface:

```sh
uv run uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Useful backend checks:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy main.py
uv run pytest
```

The backend test suite includes the card detection regression fixtures. For the
local mock HTTP/database and browser workflows, see [Bulk E2E testing](docs/BULK_E2E.md).

## Frontend

Open another terminal from the repository root:

```sh
cd frontend
cp .env.example .env.local
```

For hosted Supabase, set these values in `frontend/.env.local`:

```sh
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_SUPABASE_URL=https://hzeppgctugtrzfftpswz.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<hosted sb_publishable key>
```

For local Supabase CLI, use the values printed by `supabase status`:

```sh
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<local publishable or anon key>
```

Do not expose `SUPABASE_SECRET_KEY` or `SUPABASE_SERVICE_ROLE_KEY` through any
`NEXT_PUBLIC_*` frontend variable. The frontend is expected to call Supabase
Auth directly with a publishable key for email-password login. The backend only
receives the user's JWT afterward when the frontend calls BulkMint API routes.

If you edit `frontend/.env.local`, fully stop and restart `npm run dev`.
Next.js will otherwise keep serving the old `NEXT_PUBLIC_*` values.

For hosted Supabase, open the Supabase Dashboard and configure Authentication >
URL Configuration:

- Site URL: the production Vercel URL for production.
- Additional Redirect URLs: `http://localhost:3000/**`.
- Optional local alias: `http://127.0.0.1:3000/**` if you use that host.

For local Supabase CLI, `supabase/config.toml` sets the local Auth site URL to
`http://localhost:3000` and permits `http://127.0.0.1:3000` as an additional
redirect URL.

The committed `package-lock.json` makes npm the canonical reproducible
installer:

```sh
npm ci
npm run dev
```

The frontend is available at <http://localhost:3000>.

If dependencies are already installed, pnpm can run the same scripts:

```sh
pnpm dev
pnpm lint
pnpm build
```

To use pnpm as the installer instead, run `pnpm install`, but do not mix npm and
pnpm installations in the same working tree. Standardizing on pnpm would
require committing and maintaining a `pnpm-lock.yaml` in a separate change.

## Validation

Backend:

```sh
cd backend
uv sync --locked --all-groups
uv run ruff check .
uv run ruff format --check .
uv run mypy main.py
```

Frontend:

```sh
cd frontend
npm ci
npm run lint
npm run build
```

The current frontend calls the backend at `http://localhost:8000`, and the
backend CORS configuration permits `http://localhost:3000`. Deployment
configuration is intentionally outside this foundation phase.
