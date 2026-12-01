# VFAB cloud backend foundation

This change adds the first reusable cloud layer without changing the existing local-first clipper.

## Infrastructure already provisioned

- Supabase project: `vfab-ai-platform`
- Region: Mumbai (`ap-south-1`)
- Project ref: `puasjdfyxtzqlynwulqp`
- Supabase organization: `VFAB` (Free plan at time of setup)
- Cost quote returned by Supabase for project creation: **$0/month**

The database migrations were applied to the live project and checked with Supabase's project linter. Security, performance and health checks returned no current warnings.

## Data model

The database includes profiles, workspaces and workspace roles, projects, jobs, ranked clips, media asset metadata, brand kits, publishing-account references, publish tasks, usage events and audit logs.

Row Level Security is enabled on all application tables. Database triggers also reject child records that reference parent projects, jobs, clips or publishing accounts from a different workspace. A new Auth user receives a profile and a personal workspace. Usage metering and audit-log writes are not allowed from end-user sessions. OAuth credentials must be held in a server-side secret store; `publishing_accounts.credential_ref` is only a reference, never a raw token.

The private Storage bucket is `vfab-private`; object paths must be rooted at the workspace UUID. Storage policies use workspace membership and role checks. The Free-tier test bucket has a 50 MiB per-object ceiling; the Python client enforces the same limit.

## Python client

`streamclipper.cloud.SupabaseClient` uses Python's standard library; it does not add a runtime dependency. It supports:
- Supabase email/password sign-up and sign-in, refresh, and current-user lookup.
- Workspace list/create.
- Project, job and ranked-clip reads; project and job creation, job status updates, clip upserts, and sign-out.
- Private Storage upload and expiring signed download URLs.

The VFAB application defaults to its own project URL and publishable key; both can be overridden with `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`. The key is a publishable client key, not a secret. Every data operation uses the signed-in user's access token and Postgres Row Level Security. Never put a Supabase service-role key in the desktop, Android, browser, or a distributed client.

## Optional AI provider

The existing story-analysis pipeline also supports OpenAI Chat Completions through the standard-library HTTP transport. Set `OPENAI_API_KEY` in the trusted process environment and select `openai` in Advanced options. The default model is `gpt-6.2-sol` for strong clip analysis at lower cost; set `OPENAI_MODEL=gpt-6.2-astra` for the flagship reasoning model. Both support the Chat Completions endpoint used by this adapter. The request uses JSON mode and `store: false`. API usage is billed separately by OpenAI; check the live model pricing before processing long recordings. Keys are never stored in source control or sent to browsers.

## Configuration

The built-in VFAB project configuration works without local environment variables. To point a development build at a different Supabase project, override the URL/key. On Windows PowerShell, use:

```powershell
$env:SUPABASE_URL = "https://puasjdfyxtzqlynwulqp.supabase.co"
$env:SUPABASE_PUBLISHABLE_KEY = "<your Supabase publishable key>"
$env:OPENAI_API_KEY = "<optional OpenAI API key>"
$env:OPENAI_MODEL = "gpt-6.2-sol"
```

The OpenAI key is optional. Without it, Ollama and Gemini remain selectable only when their services/credentials are available. These values belong in environment settings, not in source code or screenshots.

```text
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
```

For older projects, `SUPABASE_ANON_KEY` is accepted as a compatibility fallback. The client rejects non-HTTPS project URLs.

## Dashboard connection now implemented

Open **Settings → VFAB cloud account** in the local dashboard. You can create an account or sign in with email/password. If Supabase email confirmation is enabled, confirm the email first. The dashboard keeps the access/refresh tokens server-side in memory and gives the browser an opaque HttpOnly, SameSite cookie. Sign in again after restarting the dashboard; server-side sessions are intentionally not written to disk.

When signed in, new local jobs automatically create a Supabase project/job record. Progress/status is synced in the background (coalesced to avoid frequent writes), and finished jobs sync ranked clip metadata: score, category, title, timestamps, reason and selected text metadata. Use **Sync local projects** to attach and sync jobs already on this computer.

**Video bytes are not uploaded.** Source recordings, local paths, rendered MP4s, thumbnails and CapCut drafts remain on the computer. The cloud copy is metadata only; it cannot remotely render or play local clips. Cloud account sync is disabled in `--lan` mode because that mode currently shares one local workspace and one access token across devices.

## Important product boundary

This is not yet a cloud-processing service or multi-user SaaS. The processing queue and media library remain local to this installation. Supabase isolates cloud rows by workspace, but the current local dashboard/JobStore is not partitioned into independent local-user libraries. Cloud sync is a personal metadata backup/account connection, not a secure public team service. Remote workers, cloud file storage/playback, billing, quotas, account recovery and production tenant isolation remain separate work.

The existing Render blueprint remains a paid, private, single-owner configuration. No Render service has been deployed. Do not expose the current dashboard as a multi-user app.

## Tests

`tests/test_cloud.py` exercises the REST/Auth/Storage adapter with a fake HTTP transport. `tests/test_dashboard_cloud.py` tests dashboard sign-in, cookies, local-job metadata sync, sign-out, email-confirmation flow and LAN-mode restrictions. Neither requires live credentials or uploads real media.
