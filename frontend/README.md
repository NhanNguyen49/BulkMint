# BulkMint Frontend

This is the local Next.js app for BulkMint. It talks directly to Supabase Auth
from the browser for email-password login, then sends the Supabase access token
to the local FastAPI backend for protected BulkMint API calls.

## Local Environment

Create `frontend/.env.local`:

```sh
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_SUPABASE_URL=https://hzeppgctugtrzfftpswz.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<hosted sb_publishable key>
```

For local Supabase CLI instead of hosted Supabase, use the API URL and
publishable or anon key printed by `supabase status`:

```sh
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<local publishable or anon key>
```

Never put `SUPABASE_SECRET_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, or any other
secret key in a `NEXT_PUBLIC_*` frontend variable. Browser code can only use a
publishable key or legacy anon key.

Next.js reads `NEXT_PUBLIC_*` values when the dev server starts. After changing
`frontend/.env.local`, stop `npm run dev` and start it again.

## Supabase Auth URLs

Hosted Supabase projects must allow the local frontend URL in Auth URL
configuration:

- Site URL: the production Vercel URL for production projects.
- Additional Redirect URLs: `http://localhost:3000/**`.
- Optional, only if you browse locally through that host:
  `http://127.0.0.1:3000/**`.

Email-password login posts directly from the browser to
`<NEXT_PUBLIC_SUPABASE_URL>/auth/v1/token?grant_type=password`. Do not proxy
this request through FastAPI just to work around CORS; fix the Supabase project
URL, key, browser cache, network policy, or Dashboard URL configuration instead.

## Run

```sh
npm ci
npm run dev
```

Open <http://localhost:3000>.

## Validation

```sh
npm run lint
npm run build
```
