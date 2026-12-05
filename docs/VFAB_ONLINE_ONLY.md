# VFAB online-only cloud migration

## What has changed

The online architecture has three independently deployed parts:

1. **Browser app** — authentication, upload/link intake, project/job listing and progress.
2. **Supabase Edge Function** — verifies the user's JWT, checks workspace membership, creates signed private uploads, creates project/job rows, and returns workspace-scoped job metadata.
3. **Cloud worker** — a long-running Python/FFmpeg process that polls queued jobs, downloads sources, runs the existing StreamClipper VOD pipeline, then uploads MP4s/thumbnails and writes clip metadata.

The worker runs outside Edge Functions. Supabase Edge Functions have a 256 MiB memory ceiling and a 150-second wall-clock limit on Free (400 seconds on Pro), so they must not render long videos. See https://supabase.com/docs/guides/functions/limits.

## Live project

- Supabase project: \`puasjdfyxtzqlynwulqp\`
- Region: Mumbai (\`ap-south-1\`)
- Edge Function: \`vfab-cloud-api\`
- Function source: \`supabase/functions/vfab-cloud-api/index.ts\`
- Invocation URL: \`https://puasjdfyxtzqlynwulqp.supabase.co/functions/v1/vfab-cloud-api\`

The function requires a signed-in user's Supabase JWT. It never reads or returns the service-role key. Browser/API calls use the publishable key and user JWT; only the worker is allowed to use a server-side secret key.

## Supported API actions

POST JSON to the function with the user's \`Authorization: Bearer <access_token>\` and \`apikey: <publishable_key>\` headers.

- \`{"action":"dashboard"}\` — workspaces, latest jobs, clip metadata and asset metadata visible to the signed-in user.
- \`{"action":"create-upload","workspace_id":"...","file_name":"video.mp4","file_size":12345,"content_type":"video/mp4"}\` — returns a signed private Storage upload.
- \`{"action":"create-job","workspace_id":"...","source_object_path":"...","file_size":12345,"options":{...}}\` — queues an uploaded VOD.
- \`{"action":"create-job","workspace_id":"...","source_url":"https://www.youtube.com/watch?v=...","options":{...}}\` — queues a supported YouTube, Twitch or Kick VOD link.

Upload order: request a signed upload, upload with Supabase Storage \`uploadToSignedUrl(path, token, file)\`, then create the job using the returned object path. The job is not queued until the upload exists.

## Worker deployment

Build the image from the repository root:

\`\`\`bash
docker build -f cloud_worker/Dockerfile -t vfab-cloud-worker .
docker run --restart unless-stopped \\
  -e SUPABASE_URL=https://puasjdfyxtzqlynwulqp.supabase.co \\
  -e SUPABASE_SECRET_KEY=<server-side-secret-key> \\
  vfab-cloud-worker
\`\`\`

Configure the worker with a Supabase secret key in the hosting provider's secret manager. Never put it in GitHub source, a browser, a Windows build or a public environment variable. Keep one worker instance until queue claiming is upgraded to an atomic database RPC; the status-conditional claim prevents two workers from claiming the same job in normal single-worker use.

The worker currently processes uploaded VODs and supported video URLs. Real-time live clipping, parallel GPU autoscaling, retries/dead-letter handling and billing metering are not enabled yet.

## Important limits and deployment blockers

- The live \`vfab-private\` bucket is private and has a verified 52,428,800-byte (50 MiB) per-object limit. Uploads above 50 MiB are rejected by the API. This is too small for most full-length recordings; use a platform URL or configure a video-grade object store (for example S3-compatible storage with multipart upload) before accepting large uploads.
- The Edge Function only handles authentication, metadata and upload authorization. It does not render video.
- The worker image is committed as deployment source; no worker compute service has been provisioned. A cloud host and a server-side Supabase secret key must be configured before queued jobs will be processed.
- The current Render blueprint previously failed planning because the account had no payment method. No paid compute or disk has been started. Do not deploy the worker until its monthly/usage cost is reviewed and authorized.
- No public website host/custom domain is connected yet. The browser application must be deployed separately.
- The current worker is an initial VOD worker, not a finished production SaaS. Add atomic queue claiming, leases/heartbeats, retry policy, worker health, concurrency limits, output retention, usage quotas, payment gates, observability and full e2e tests before public launch.

## Security

- The Edge Function is deployed with JWT verification enabled and verifies the current user again.
- All project/job/asset/clip database requests use the user's JWT and existing RLS.
- Workspace role is checked before upload or job creation.
- Source object paths are rooted under the workspace UUID.
- The worker secret stays server-side.
- Supported link hosts are restricted to YouTube, Twitch and Kick to reduce SSRF risk.
- The browser gets only short-lived signed upload URLs; source objects remain private.

## Testing checklist

1. Sign in with a test account.
2. Call \`dashboard\` and confirm only the user's workspace data appears.
3. Request a 1–50 MiB test upload and confirm a signed URL is returned.
4. Upload an MP4 with the signed token.
5. Create a job and verify it appears as \`queued\`.
6. Start one cloud worker and verify it becomes \`running\`, then \`completed\`.
7. Confirm MP4, thumbnail, clip metadata and workspace-scoped signed downloads are available.
8. Test a file above 50 MiB is rejected and unsupported source domains are blocked.
