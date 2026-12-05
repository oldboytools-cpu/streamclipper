"""Single-instance VFAB cloud worker. Requires a server-side Supabase secret key."""

import json
import logging
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from streamclipper.dashboard.jobs import build_vod_argv, parse_progress, public_progress, validate_options

LOG = logging.getLogger("vfab.worker")
BUCKET = "vfab-private"
MAX_OBJECT_BYTES = 50 * 1024 * 1024
POLL_SECONDS = float(os.getenv("VFAB_POLL_SECONDS", "5"))
REQUEST_TIMEOUT = float(os.getenv("VFAB_HTTP_TIMEOUT", "90"))


class Api:
    def __init__(self):
        self.url = os.environ["SUPABASE_URL"].rstrip("/")
        self.key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not self.key:
            raise RuntimeError("Set SUPABASE_SECRET_KEY to a Supabase secret/service-role key on the worker only.")

    def request(self, method, path, payload=None, raw=None, content_type="application/json", accept="application/json"):
        headers = {"apikey": self.key, "Authorization": "Bearer " + self.key, "Accept": accept}
        data = None
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":")).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            data = raw
            headers["Content-Type"] = content_type
        if method in ("POST", "PATCH"):
            headers["Prefer"] = "return=representation"
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
                content = response.read()
                if not content:
                    return None
                return json.loads(content.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode("utf-8", "replace")
            raise RuntimeError("Supabase request failed (%s): %s" % (exc.code, detail[:500])) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("Supabase network request failed: %s" % exc) from None

    def queued(self):
        path = "/rest/v1/jobs?" + urllib.parse.urlencode({
            "select": "id,project_id,workspace_id,kind,input,options,created_by",
            "status": "eq.queued", "order": "created_at.asc", "limit": "1",
        })
        rows = self.request("GET", path) or []
        return rows[0] if rows else None

    def claim(self, job_id):
        path = "/rest/v1/jobs?" + urllib.parse.urlencode({"id": "eq." + job_id, "status": "eq.queued"})
        rows = self.request("PATCH", path, {
            "status": "running", "stage": "starting", "started_at": now_iso(),
            "progress": {"stage": "starting", "percent": 1},
        }) or []
        return bool(rows)

    def patch_job(self, job_id, fields):
        path = "/rest/v1/jobs?" + urllib.parse.urlencode({"id": "eq." + job_id})
        self.request("PATCH", path, fields)

    def download(self, object_path, destination):
        quoted = "/".join(urllib.parse.quote(part, safe="") for part in object_path.split("/"))
        url = self.url + "/storage/v1/object/" + BUCKET + "/" + quoted
        headers = {"apikey": self.key, "Authorization": "Bearer " + self.key}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response, open(destination, "wb") as out:
            shutil.copyfileobj(response, out, length=1024 * 1024)

    def upload(self, object_path, file_path):
        size = file_path.stat().st_size
        if size > MAX_OBJECT_BYTES:
            raise RuntimeError("Output %s is larger than the current 50 MiB Storage object limit." % file_path.name)
        quoted = "/".join(urllib.parse.quote(part, safe="") for part in object_path.split("/"))
        url = self.url + "/storage/v1/object/" + BUCKET + "/" + quoted
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        self.request("POST", url.replace(self.url, ""), raw=file_path.read_bytes(), content_type=content_type,
                     accept="application/json")
        return size

    def insert_assets(self, rows):
        if rows:
            self.request("POST", "/rest/v1/assets", payload=rows)

    def upsert_clips(self, rows):
        if not rows:
            return []
        path = "/rest/v1/clips?on_conflict=job_id%2Cclip_key"
        return self.request("POST", path, payload=rows) or []


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _safe_name(value):
    name = Path(str(value)).name
    clean = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    return clean[:120] or "source.mp4"


def process_job(api, job):
    job_id = str(job["id"])
    workspace_id = str(job["workspace_id"])
    project_id = job.get("project_id")
    input_data = job.get("input") or {}
    raw_options = job.get("options") or {}
    work = Path(tempfile.mkdtemp(prefix="vfab-" + job_id[:8] + "-"))
    try:
        out_dir = work / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        source_url = str(input_data.get("source_url") or "")
        if input_data.get("source_object_path"):
            source = work / _safe_name(input_data.get("source_file_name") or "source.mp4")
            LOG.info("Downloading source for job %s", job_id)
            api.download(str(input_data["source_object_path"]), source)
            source_arg = str(source)
        elif source_url.startswith("https://"):
            source_arg = source_url
        else:
            raise RuntimeError("The queued job has no valid source video.")

        # Cloud VOD worker settings: no desktop-only CapCut drafts and CPU-safe defaults.
        options = validate_options({
            **raw_options, "mode": "vod", "render": True, "drafts": False,
            "asr": raw_options.get("asr", "regions"),
            "llm": "none",
        })
        options["device"] = "cpu"
        argv = build_vod_argv(source_arg, options, work, None)
        LOG.info("Starting clip analysis for job %s", job_id)
        proc = subprocess.Popen(argv, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
        prev = {}
        last_update = time.monotonic()
        log_path = work / "worker.log"
        with open(log_path, "w", encoding="utf-8") as log:
            for line in proc.stdout:
                log.write(line)
                log.flush()
                if line.strip():
                    LOG.info("[%s] %s", job_id, line.rstrip()[:400])
                prev = parse_progress([line], prev, int(options.get("max_clips") or 0))
                if time.monotonic() - last_update > 5:
                    progress = public_progress(prev)
                    progress["percent"] = min(90, max(3, int((progress.get("clips") or 0) * 5 + 10)))
                    api.patch_job(job_id, {"stage": progress.get("stage", "processing"), "progress": progress})
                    last_update = time.monotonic()
            return_code = proc.wait()
        if return_code != 0:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
            raise RuntimeError("Clipper exited with code %s: %s" % (return_code, tail))
        clips_json = out_dir / "clips.json"
        if not clips_json.is_file():
            raise RuntimeError("The clipper finished without producing clips.json.")
        document = json.loads(clips_json.read_text(encoding="utf-8"))
        clip_meta = sorted(document.get("clips") or [], key=lambda row: int(row.get("rank") or 999999))
        videos = sorted(p for p in out_dir.glob("*.mp4") if p.is_file())
        if not videos:
            raise RuntimeError("No clips passed the quality bar. Try lowering the minimum score.")
        clip_rows = []
        for index, video in enumerate(videos, start=1):
            meta = clip_meta[index - 1] if index <= len(clip_meta) else {}
            clip_rows.append({
                "job_id": job_id, "workspace_id": workspace_id, "rank": int(meta.get("rank") or index),
                "clip_key": video.stem, "title": str(meta.get("title") or video.stem)[:240],
                "category": str(meta.get("category") or "highlight")[:80],
                "score": meta.get("score"), "start_seconds": meta.get("start"), "end_seconds": meta.get("end"),
                "reason": str(meta.get("reason") or "")[:1000],
                "metadata": {k: meta.get(k) for k in ("description", "hashtags", "hook_headline", "breakdown") if meta.get(k) is not None},
            })
        stored_clips = api.upsert_clips(clip_rows)
        clips_by_key = {r.get("clip_key"): r.get("id") for r in stored_clips}
        assets = []
        for video in videos:
            object_path = "%s/jobs/%s/renders/%s" % (workspace_id, job_id, video.name)
            size = api.upload(object_path, video)
            assets.append({
                "workspace_id": workspace_id, "project_id": project_id, "job_id": job_id,
                "clip_id": clips_by_key.get(video.stem), "bucket_id": BUCKET,
                "object_path": object_path, "asset_type": "render", "mime_type": "video/mp4", "byte_size": size,
            })
            thumb = video.with_name(video.stem + "_thumb.jpg")
            if thumb.is_file():
                thumb_path = "%s/jobs/%s/thumbnails/%s" % (workspace_id, job_id, thumb.name)
                thumb_size = api.upload(thumb_path, thumb)
                assets.append({
                    "workspace_id": workspace_id, "project_id": project_id, "job_id": job_id,
                    "clip_id": clips_by_key.get(video.stem), "bucket_id": BUCKET,
                    "object_path": thumb_path, "asset_type": "thumbnail", "mime_type": "image/jpeg", "byte_size": thumb_size,
                })
        api.insert_assets(assets)
        api.patch_job(job_id, {
            "status": "completed", "stage": "completed", "progress": {"stage": "completed", "percent": 100, "clips": len(videos)},
            "ended_at": now_iso(), "error_message": None,
        })
        LOG.info("Job %s completed with %s clip(s)", job_id, len(videos))
    except Exception as exc:
        message = str(exc)[:2000]
        LOG.exception("Job %s failed", job_id)
        api.patch_job(job_id, {
            "status": "failed", "stage": "failed", "error_message": message,
            "progress": {"stage": "failed", "percent": 100}, "ended_at": now_iso(),
        })
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    api = Api()
    LOG.info("VFAB cloud worker started; polling every %ss", POLL_SECONDS)
    while True:
        try:
            job = api.queued()
            if not job:
                time.sleep(POLL_SECONDS)
                continue
            if api.claim(str(job["id"])):
                process_job(api, job)
        except KeyboardInterrupt:
            LOG.info("Worker stopping")
            return
        except Exception:
            LOG.exception("Worker loop error")
            time.sleep(max(POLL_SECONDS, 10))


if __name__ == "__main__":
    main()
