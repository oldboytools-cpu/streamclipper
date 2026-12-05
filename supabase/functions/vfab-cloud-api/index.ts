import { createClient } from "npm:@supabase/supabase-js@2";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, apikey, content-type, x-client-info",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store",
};
const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;
const BUCKET = "vfab-private";

function reply(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: cors });
}
function cleanFileName(value: unknown) {
  const raw = String(value ?? "").split(/[\\/]/).pop() ?? "";
  const name = raw.normalize("NFKC").replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^\.+/, "").slice(0, 100);
  if (!name || !/\.(mp4|mov|mkv|webm|m4v)$/i.test(name)) {
    throw new Error("Use an MP4, MOV, MKV, WEBM or M4V video.");
  }
  return name;
}
function allowedSourceUrl(value: unknown) {
  const raw = String(value ?? "").trim();
  if (!raw || raw.length > 2048) throw new Error("Enter a valid video URL.");
  let url: URL;
  try { url = new URL(raw); } catch { throw new Error("Enter a valid video URL."); }
  if (url.protocol !== "https:") throw new Error("Only HTTPS video links are accepted.");
  const host = url.hostname.toLowerCase();
  const allowed = ["youtube.com", "youtu.be", "twitch.tv", "kick.com"];
  if (!allowed.some((domain) => host === domain || host.endsWith("." + domain))) {
    throw new Error("Supported links: YouTube, Twitch and Kick.");
  }
  return url.toString();
}
function cleanOptions(raw: Record<string, unknown> = {}) {
  const number = (v: unknown, fallback: number, min: number, max: number) => {
    const n = Number(v);
    return Number.isFinite(n) ? Math.max(min, Math.min(max, n)) : fallback;
  };
  const ratio = raw.ratio === "1:1" ? "1:1" : "9:16";
  const asr = ["regions", "full", "none", "turbo"].includes(String(raw.asr)) ? String(raw.asr) : "regions";
  return {
    mode: "vod",
    min_score: number(raw.min_score, 50, 0, 100),
    max_clips: Math.trunc(number(raw.max_clips, 0, 0, 50)),
    ratio,
    asr,
    render: true,
    drafts: false,
    llm: "none",
    preset: typeof raw.preset === "string" ? raw.preset.slice(0, 80) : "",
    caption_style: typeof raw.caption_style === "string" ? raw.caption_style.slice(0, 80) : "auto",
    hook_style: typeof raw.hook_style === "string" ? raw.hook_style.slice(0, 80) : "bold-box",
  };
}
Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  try {
    const url = Deno.env.get("SUPABASE_URL");
    const key = Deno.env.get("SUPABASE_ANON_KEY") ?? Deno.env.get("SUPABASE_PUBLISHABLE_KEY");
    const authorization = req.headers.get("Authorization") ?? "";
    if (!url || !key || !authorization.startsWith("Bearer ")) {
      return reply(401, { error: "Sign in to VFAB first." });
    }
    const supabase = createClient(url, key, {
      global: { headers: { Authorization: authorization } },
      auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false },
    });
    const { data: userData, error: userError } = await supabase.auth.getUser();
    if (userError || !userData.user) return reply(401, { error: "Your session is invalid. Sign in again." });
    const user = userData.user;

    let body: Record<string, unknown> = {};
    if (req.method === "POST") {
      body = await req.json();
      if (!body || typeof body !== "object" || Array.isArray(body)) return reply(400, { error: "Invalid request." });
    }
    const action = String(body.action ?? new URL(req.url).searchParams.get("action") ?? "");

    if (action === "dashboard") {
      const { data: memberships, error: memberError } = await supabase
        .from("workspace_members").select("workspace_id,role").eq("user_id", user.id);
      if (memberError) throw memberError;
      const ids = (memberships ?? []).map((m: { workspace_id: string }) => m.workspace_id);
      if (!ids.length) return reply(200, { workspaces: [], jobs: [], clips: [], assets: [] });
      const [{ data: workspaces, error: workspaceError }, { data: jobs, error: jobError }] = await Promise.all([
        supabase.from("workspaces").select("id,name,owner_id,created_at").in("id", ids).order("created_at", { ascending: true }),
        supabase.from("jobs").select("id,project_id,workspace_id,kind,status,stage,progress,error_message,created_at,ended_at")
          .in("workspace_id", ids).order("created_at", { ascending: false }).limit(30),
      ]);
      if (workspaceError) throw workspaceError;
      if (jobError) throw jobError;
      const jobIds = (jobs ?? []).map((j: { id: string }) => j.id);
      if (!jobIds.length) return reply(200, { workspaces: workspaces ?? [], jobs: jobs ?? [], clips: [], assets: [] });
      const [{ data: clips, error: clipError }, { data: assets, error: assetError }] = await Promise.all([
        supabase.from("clips").select("id,job_id,rank,clip_key,title,category,score,start_seconds,end_seconds,reason,metadata")
          .in("job_id", jobIds).order("rank", { ascending: true }),
        supabase.from("assets").select("id,job_id,clip_id,object_path,asset_type,mime_type,byte_size")
          .in("job_id", jobIds),
      ]);
      if (clipError) throw clipError;
      if (assetError) throw assetError;
      return reply(200, { workspaces: workspaces ?? [], jobs: jobs ?? [], clips: clips ?? [], assets: assets ?? [] });
    }

    if (action === "create-upload") {
      const workspaceId = String(body.workspace_id ?? "");
      const fileName = cleanFileName(body.file_name);
      const fileSize = Number(body.file_size);
      const contentType = String(body.content_type ?? "video/mp4").slice(0, 100);
      if (!/^[0-9a-f-]{36}$/i.test(workspaceId)) return reply(400, { error: "Invalid workspace." });
      if (!Number.isSafeInteger(fileSize) || fileSize <= 0 || fileSize > MAX_UPLOAD_BYTES) {
        return reply(413, { error: "This Supabase project currently allows video uploads up to 50 MiB. Use a supported video link for larger recordings." });
      }
      const { data: membership, error: membershipError } = await supabase.from("workspace_members")
        .select("role").eq("workspace_id", workspaceId).eq("user_id", user.id).maybeSingle();
      if (membershipError || !membership) return reply(403, { error: "You do not have access to this workspace." });
      if (!["owner", "admin", "editor"].includes(membership.role)) return reply(403, { error: "Editor access is required to upload videos." });
      const objectPath = workspaceId + "/sources/" + crypto.randomUUID() + "-" + fileName;
      const { data, error } = await supabase.storage.from(BUCKET).createSignedUploadUrl(objectPath);
      if (error || !data) throw error ?? new Error("Could not create an upload URL.");
      return reply(200, { bucket: BUCKET, path: objectPath, token: data.token, signed_url: data.signedUrl, file_size: fileSize, content_type: contentType });
    }

    if (action === "create-job") {
      const workspaceId = String(body.workspace_id ?? "");
      if (!/^[0-9a-f-]{36}$/i.test(workspaceId)) return reply(400, { error: "Select a workspace." });
      const { data: membership, error: membershipError } = await supabase.from("workspace_members")
        .select("role").eq("workspace_id", workspaceId).eq("user_id", user.id).maybeSingle();
      if (membershipError || !membership || !["owner", "admin", "editor"].includes(membership.role)) {
        return reply(403, { error: "You do not have edit access to this workspace." });
      }
      const options = cleanOptions((body.options ?? {}) as Record<string, unknown>);
      const objectPath = String(body.source_object_path ?? "");
      const sourceUrl = body.source_url ? allowedSourceUrl(body.source_url) : "";
      let kind = "vod";
      let input: Record<string, unknown>;
      let sourceType = "youtube";
      let sourceLabel = "Video link";
      if (objectPath) {
        if (!objectPath.startsWith(workspaceId + "/sources/") || objectPath.includes("..")) {
          return reply(400, { error: "Invalid uploaded video path." });
        }
        const pieces = objectPath.split("/");
        const folder = pieces.slice(0, -1).join("/");
        const { data: objects, error: listError } = await supabase.storage.from(BUCKET).list(folder, { search: pieces[pieces.length - 1] });
        if (listError || !(objects ?? []).some((o: { name: string }) => o.name === pieces[pieces.length - 1])) {
          return reply(400, { error: "The uploaded video was not found. Upload it again." });
        }
        kind = "upload";
        sourceType = "upload";
        sourceLabel = pieces[pieces.length - 1];
        input = { source_object_path: objectPath, source_file_name: sourceLabel, bucket: BUCKET };
      } else if (sourceUrl) {
        input = { source_url: sourceUrl, bucket: BUCKET };
        const host = new URL(sourceUrl).hostname.toLowerCase();
        sourceType = host.includes("twitch") ? "twitch" : host.includes("kick") ? "kick" : "youtube";
        sourceLabel = sourceUrl;
      } else {
        return reply(400, { error: "Upload a video or paste a YouTube, Twitch or Kick video link." });
      }

      let projectId = String(body.project_id ?? "");
      if (projectId) {
        const { data: project, error: projectError } = await supabase.from("projects")
          .select("id").eq("id", projectId).eq("workspace_id", workspaceId).maybeSingle();
        if (projectError || !project) return reply(404, { error: "Project not found in this workspace." });
      } else {
        const { data: project, error: projectError } = await supabase.from("projects").insert({
          workspace_id: workspaceId, created_by: user.id,
          name: String(body.project_name ?? "Untitled video").slice(0, 120) || "Untitled video",
          source_url: sourceUrl || null, source_type: sourceType,
          status: "queued", settings: options,
        }).select("id").single();
        if (projectError || !project) throw projectError ?? new Error("Could not create project.");
        projectId = project.id;
      }
      const jobId = crypto.randomUUID();
      const { error: jobError } = await supabase.from("jobs").insert({
        id: jobId, project_id: projectId, workspace_id: workspaceId, created_by: user.id,
        kind, status: "queued", stage: "queued", input, options,
      });
      if (jobError) throw jobError;
      if (objectPath) {
        const { error: assetError } = await supabase.from("assets").insert({
          workspace_id: workspaceId, project_id: projectId, job_id: jobId,
          bucket_id: BUCKET, object_path: objectPath, asset_type: "source",
          mime_type: "video/" + (objectPath.split(".").pop() ?? "mp4").toLowerCase(),
          byte_size: Number(body.file_size) || null,
        });
        if (assetError) throw assetError;
      }
      return reply(201, { job_id: jobId, project_id: projectId, workspace_id: workspaceId, status: "queued", source_label: sourceLabel });
    }

    return reply(400, { error: "Unknown action." });
  } catch (error) {
    console.error("VFAB cloud API error:", error instanceof Error ? error.message : String(error));
    return reply(500, { error: "VFAB could not complete that request. Check the project logs or try again." });
  }
});