"""Secure, dependency-free Supabase client for VFAB cloud features.

Use only a Supabase publishable/anon key in the client. Never put a service-role
key in a desktop, mobile, browser, or distributed application.
"""

# ruff: noqa: I001
from __future__ import annotations

import dataclasses
import json
import os
import uuid
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen


# A Supabase publishable key is designed to be present in client applications. Database
# authorization is enforced by Row Level Security; never replace this with a service-role key.
DEFAULT_SUPABASE_URL = "https://puasjdfyxtzqlynwulqp.supabase.co"
DEFAULT_SUPABASE_PUBLISHABLE_KEY = "sb_publishable_kqzqDRfZ56xq5OhQbM1UtQ_HyhGnh1i"


class CloudError(RuntimeError):
    """A sanitized Supabase/API error."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


@dataclasses.dataclass(frozen=True)
class CloudConfig:
    url: str
    publishable_key: str
    timeout: float = 20.0

    @classmethod
    def from_env(cls) -> "CloudConfig":
        url = (
            os.environ.get("SUPABASE_URL") or DEFAULT_SUPABASE_URL
        ).strip().rstrip("/")
        key = (
            os.environ.get("SUPABASE_PUBLISHABLE_KEY")
            or os.environ.get("SUPABASE_ANON_KEY")
            or DEFAULT_SUPABASE_PUBLISHABLE_KEY
        ).strip()
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise CloudError("SUPABASE_URL must be an HTTPS URL.")
        return cls(url=url, publishable_key=key)


class SupabaseClient:
    """Small REST/Auth/Storage client using only Python's standard library.

    All data operations use the caller's access token so Postgres Row Level
    Security remains the authorization boundary. This client deliberately
    has no service-role-key support.
    """

    def __init__(
        self,
        config: CloudConfig,
        timeout: Optional[float] = None,
        opener: Optional[Callable[..., Any]] = None,
    ):
        self.config = config
        self.timeout = float(timeout if timeout is not None else config.timeout)
        self._opener = opener or urlopen

    @classmethod
    def from_env(cls) -> "SupabaseClient":
        return cls(CloudConfig.from_env())

    def _request(
        self,
        method: str,
        path: str,
        *,
        access_token: Optional[str] = None,
        payload: Optional[dict] = None,
        raw: Optional[bytes] = None,
        content_type: str = "application/json",
        extra_headers: Optional[dict] = None,
    ) -> Any:
        if not path.startswith("/") or ".." in path.split("/"):
            raise CloudError("Invalid cloud API path.")
        url = self.config.url + path
        headers = {
            "apikey": self.config.publishable_key,
            "Accept": "application/json",
        }
        if access_token:
            headers["Authorization"] = "Bearer " + access_token
        body = raw
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = content_type
        elif raw is not None:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)

        request = Request(url, data=body, headers=headers, method=method.upper())
        try:
            response = self._opener(request, timeout=self.timeout)
            with response:
                data = response.read()
        except HTTPError as exc:
            try:
                raw_error = exc.read().decode("utf-8", "replace")
                details = json.loads(raw_error) if raw_error else {}
                message = (
                    details.get("msg")
                    or details.get("message")
                    or details.get("error_description")
                    or details.get("error")
                )
            except Exception:
                message = ""
            # Avoid leaking credential-bearing response bodies into logs.
            raise CloudError(str(message or "Cloud request failed."), exc.code) from None
        except (URLError, TimeoutError, OSError):
            raise CloudError("Cloud service could not be reached.") from None

        if not data:
            return None
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return data

    @staticmethod
    def _require_token(access_token: str) -> str:
        token = (access_token or "").strip()
        if not token or len(token) > 8192:
            raise CloudError("A valid signed-in session is required.")
        return token

    def sign_up(self, email: str, password: str, display_name: str = "") -> dict:
        email = (email or "").strip()
        if not email or "@" not in email:
            raise CloudError("Enter a valid email address.")
        if len(password or "") < 8:
            raise CloudError("Password must contain at least 8 characters.")
        payload = {"email": email, "password": password}
        if display_name.strip():
            payload["data"] = {"name": display_name.strip()[:120]}
        return self._request("POST", "/auth/v1/signup", payload=payload)

    def sign_in(self, email: str, password: str) -> dict:
        payload = {"email": (email or "").strip(), "password": password or ""}
        return self._request(
            "POST",
            "/auth/v1/token?" + urlencode({"grant_type": "password"}),
            payload=payload,
        )

    def refresh_session(self, refresh_token: str) -> dict:
        token = (refresh_token or "").strip()
        if not token:
            raise CloudError("Refresh token is missing.")
        return self._request(
            "POST",
            "/auth/v1/token?" + urlencode({"grant_type": "refresh_token"}),
            payload={"refresh_token": token},
        )

    def get_user(self, access_token: str) -> dict:
        return self._request(
            "GET", "/auth/v1/user", access_token=self._require_token(access_token)
        )

    def sign_out(self, access_token: str) -> None:
        self._request(
            "POST", "/auth/v1/logout", access_token=self._require_token(access_token)
        )

    @staticmethod
    def _workspace_uuid(workspace_id: str) -> str:
        try:
            return str(uuid.UUID(str(workspace_id)))
        except (TypeError, ValueError, AttributeError):
            raise CloudError("Workspace ID must be a valid UUID.") from None

    def list_workspaces(self, access_token: str) -> list:
        query = urlencode(
            {"select": "id,name,owner_id,created_at", "order": "created_at.asc"}
        )
        result = self._request(
            "GET",
            "/rest/v1/workspaces?" + query,
            access_token=self._require_token(access_token),
        )
        return result if isinstance(result, list) else []

    def create_workspace(self, access_token: str, name: str) -> dict:
        token = self._require_token(access_token)
        user = self.get_user(token)
        clean_name = (name or "").strip()
        if not clean_name or len(clean_name) > 120:
            raise CloudError("Workspace name must be 1–120 characters.")
        result = self._request(
            "POST",
            "/rest/v1/workspaces",
            access_token=token,
            payload={"name": clean_name, "owner_id": user["id"]},
            extra_headers={"Prefer": "return=representation"},
        )
        return result[0] if isinstance(result, list) and result else result

    def list_projects(self, access_token: str, workspace_id: str) -> list:
        workspace_id = self._workspace_uuid(workspace_id)
        query = urlencode({
            "select": "id,workspace_id,name,source_url,source_type,status,settings,created_at,updated_at",
            "workspace_id": "eq." + workspace_id,
            "order": "created_at.desc",
        })
        result = self._request(
            "GET", "/rest/v1/projects?" + query,
            access_token=self._require_token(access_token),
        )
        return result if isinstance(result, list) else []

    def list_jobs(self, access_token: str, workspace_id: str, limit: int = 100) -> list:
        workspace_id = self._workspace_uuid(workspace_id)
        limit = max(1, min(int(limit), 500))
        query = urlencode({
            "select": (
                "id,project_id,workspace_id,kind,status,stage,progress,error_message,"
                "created_at,started_at,ended_at"
            ),
            "workspace_id": "eq." + workspace_id,
            "order": "created_at.desc",
            "limit": str(limit),
        })
        result = self._request(
            "GET", "/rest/v1/jobs?" + query,
            access_token=self._require_token(access_token),
        )
        return result if isinstance(result, list) else []

    def list_clips(self, access_token: str, job_id: str) -> list:
        job_id = str(job_id or "").strip()
        if not job_id or len(job_id) > 160:
            raise CloudError("A valid job ID is required.")
        query = urlencode({
            "select": (
                "id,job_id,workspace_id,rank,clip_key,title,category,score,"
                "start_seconds,end_seconds,reason,metadata"
            ),
            "job_id": "eq." + job_id,
            "order": "rank.asc",
        })
        result = self._request(
            "GET", "/rest/v1/clips?" + query,
            access_token=self._require_token(access_token),
        )
        return result if isinstance(result, list) else []

    def create_project(
        self,
        access_token: str,
        workspace_id: str,
        name: str,
        source_url: str = "",
        source_type: str = "unknown",
        settings: Optional[dict] = None,
    ) -> dict:
        token = self._require_token(access_token)
        user = self.get_user(token)
        workspace_id = self._workspace_uuid(workspace_id)
        payload = {
            "workspace_id": workspace_id,
            "created_by": user["id"],
            "name": (name or "Untitled project").strip()[:120],
            "source_url": source_url or None,
            "source_type": source_type,
            "settings": settings or {},
        }
        result = self._request(
            "POST", "/rest/v1/projects", access_token=token,
            payload=payload, extra_headers={"Prefer": "return=representation"}
        )
        return result[0] if isinstance(result, list) and result else result

    def create_job(
        self,
        access_token: str,
        workspace_id: str,
        job_id: str,
        kind: str,
        project_id: Optional[str] = None,
        input_data: Optional[dict] = None,
        options: Optional[dict] = None,
    ) -> dict:
        token = self._require_token(access_token)
        user = self.get_user(token)
        workspace_id = self._workspace_uuid(workspace_id)
        payload = {
            "id": job_id,
            "workspace_id": workspace_id,
            "created_by": user["id"],
            "kind": kind,
            "project_id": project_id,
            "input": input_data or {},
            "options": options or {},
            "status": "queued",
        }
        result = self._request(
            "POST", "/rest/v1/jobs", access_token=token,
            payload=payload, extra_headers={"Prefer": "return=representation"}
        )
        return result[0] if isinstance(result, list) and result else result

    def update_job(
        self, access_token: str, job_id: str, fields: dict
    ) -> list:
        allowed = {
            "status", "stage", "progress", "error_message",
            "started_at", "ended_at", "options",
        }
        if not isinstance(fields, dict) or not fields or set(fields) - allowed:
            raise CloudError("Job update contains unsupported fields.")
        query = urlencode({"id": "eq." + str(job_id)})
        return self._request(
            "PATCH",
            "/rest/v1/jobs?" + query,
            access_token=self._require_token(access_token),
            payload=fields,
            extra_headers={"Prefer": "return=representation"},
        )

    def upsert_clips(
        self, access_token: str, clips: list, *, on_conflict: str = "job_id,clip_key"
    ) -> list:
        if not isinstance(clips, list) or not clips:
            return []
        allowed = {
            "job_id", "workspace_id", "rank", "clip_key", "title",
            "category", "score", "start_seconds", "end_seconds", "reason", "metadata",
        }
        rows = []
        for clip in clips:
            if not isinstance(clip, dict) or set(clip) - allowed:
                raise CloudError("Clip record contains unsupported fields.")
            rows.append(clip)
        query = urlencode({"on_conflict": on_conflict})
        return self._request(
            "POST",
            "/rest/v1/clips?" + query,
            access_token=self._require_token(access_token),
            payload=rows,
            extra_headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )

    @staticmethod
    def _object_path(bucket: str, path: str) -> str:
        bucket = (bucket or "").strip()
        parts = [p for p in (path or "").split("/") if p]
        if not bucket or not parts or any(p in (".", "..") for p in parts):
            raise CloudError("Invalid storage object path.")
        return quote(bucket, safe="") + "/" + "/".join(quote(p, safe="") for p in parts)

    def upload_asset(
        self,
        access_token: str,
        workspace_id: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        bucket: str = "vfab-private",
        upsert: bool = False,
    ) -> dict:
        workspace_id = self._workspace_uuid(workspace_id)
        path = self._object_path(bucket, workspace_id + "/" + object_name)
        if not isinstance(data, bytes):
            raise CloudError("Asset content must be bytes.")
        if len(data) > 50 * 1024 * 1024:
            raise CloudError("Asset exceeds the 50 MiB private Storage upload limit.")
        return self._request(
            "POST",
            "/storage/v1/object/" + path,
            access_token=self._require_token(access_token),
            raw=data,
            content_type=content_type,
            extra_headers={"x-upsert": "true" if upsert else "false"},
        )

    def create_signed_download_url(
        self, access_token: str, object_name: str, expires_in: int = 300,
        workspace_id: str = "", bucket: str = "vfab-private"
    ) -> str:
        if not 1 <= int(expires_in) <= 604800:
            raise CloudError("Signed URL expiry must be between 1 and 604800 seconds.")
        workspace_id = self._workspace_uuid(workspace_id)
        path = self._object_path(bucket, workspace_id + "/" + object_name)
        result = self._request(
            "POST",
            "/storage/v1/object/sign/" + path,
            access_token=self._require_token(access_token),
            payload={"expiresIn": int(expires_in)},
        )
        signed = result.get("signedURL") if isinstance(result, dict) else None
        if not signed:
            raise CloudError("Storage did not return a signed download URL.")
        if signed.startswith("http://") or signed.startswith("https://"):
            return signed
        return self.config.url + (signed if signed.startswith("/") else "/" + signed)
