import json
import time
from types import SimpleNamespace

from dashboard_util import start, stop


class FakeCloudClient:
    def __init__(self):
        self.config = SimpleNamespace(url="https://vf-ab-test.supabase.co")
        self.projects = []
        self.jobs = []
        self.updates = []
        self.clips = []
        self.signed_out = []

    def sign_in(self, email, password):
        assert email == "creator@example.com"
        assert password == "a-long-test-password"
        return {"access_token": "access-test", "refresh_token": "refresh-test", "expires_in": 3600}

    def get_user(self, access_token):
        if access_token == "access-test":
            return {"id": "user-1", "email": "creator@example.com"}
        return {"id": "user-2", "email": "other@example.com"}

    def list_workspaces(self, access_token):
        if access_token == "access-test":
            return [{"id": "11111111-1111-4111-8111-111111111111", "name": "My Studio", "owner_id": "user-1"}]
        return [{"id": "33333333-3333-4333-8333-333333333333", "name": "Other Studio", "owner_id": "user-2"}]

    def create_workspace(self, access_token, name):
        raise AssertionError("signup trigger should already create a workspace")

    def create_project(self, access_token, workspace_id, name, source_url="", source_type="unknown", settings=None):
        project_number = len(self.projects) + 2
        row = {
            "id": f"{project_number:08d}-2222-4222-8222-222222222222",
            "workspace_id": workspace_id,
            "name": name,
            "source_url": source_url,
            "source_type": source_type,
            "settings": settings or {},
        }
        self.projects.append(row)
        return row

    def create_job(self, access_token, workspace_id, job_id, kind, project_id=None, input_data=None, options=None):
        row = {
            "id": job_id,
            "workspace_id": workspace_id,
            "kind": kind,
            "project_id": project_id,
            "input": input_data or {},
            "options": options or {},
        }
        self.jobs.append(row)
        return row

    def update_job(self, access_token, job_id, fields):
        self.updates.append((job_id, dict(fields)))
        return []

    def upsert_clips(self, access_token, rows):
        self.clips.extend(dict(row) for row in rows)
        return rows

    def sign_out(self, access_token):
        self.signed_out.append(access_token)


def test_cloud_signin_and_local_job_metadata_sync(tmp_path, monkeypatch):
    dash = start(tmp_path, monkeypatch)
    fake = FakeCloudClient()
    dash.srv.cloud_client = fake
    try:
        status, headers, body = dash.req(
            "POST",
            "/api/cloud/signin",
            {"email": "creator@example.com", "password": "a-long-test-password"},
        )
        assert status == 200
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        assert cookie.startswith("sc_cloud=")
        assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
        assert b"access-test" not in body and b"refresh-test" not in body

        status, account = dash.json("GET", "/api/cloud", cookie=cookie)
        assert status == 200 and account["connected"] is True
        assert account["email"] == "creator@example.com"
        assert account["workspace_name"] == "My Studio"

        status, job = dash.json(
            "POST",
            "/api/jobs",
            {"source": "https://www.youtube.com/watch?v=cloud-test", "max_clips": 2},
            cookie=cookie,
        )
        assert status == 201
        dash.wait(job["id"])

        deadline = time.time() + 5
        while time.time() < deadline and not fake.clips:
            time.sleep(0.05)
        assert len(fake.projects) == 1
        assert fake.projects[0]["source_type"] == "youtube"
        assert fake.projects[0]["source_url"].startswith("https://www.youtube.com/")
        assert len(fake.jobs) == 1
        assert fake.jobs[0]["project_id"] == fake.projects[0]["id"]
        assert fake.updates and fake.updates[-1][1]["status"] == "completed"
        assert fake.clips and all(row["workspace_id"] == "11111111-1111-4111-8111-111111111111" for row in fake.clips)
        assert all("mp4_url" not in row and "thumb_url" not in row for row in fake.clips)

        stored = json.loads((dash.srv.store.job_dir(job["id"]) / "job.json").read_text(encoding="utf-8"))
        assert stored["cloud_project_id"] == fake.projects[0]["id"]
        assert stored["cloud_workspace_id"] == "11111111-1111-4111-8111-111111111111"
        assert stored["cloud_job_created"] is True
        first_remote_job_id = stored["cloud_job_id"]
        assert first_remote_job_id == fake.jobs[0]["id"] and first_remote_job_id != job["id"]
        assert fake.updates[-1][0] == first_remote_job_id
        assert all(row["job_id"] == first_remote_job_id for row in fake.clips)
        assert "access-test" not in json.dumps(stored) and "refresh-test" not in json.dumps(stored)

        # Reusing this local workspace with a second cloud account gets new remote IDs,
        # rather than pointing the second account at the first account's project/job.
        dash.srv.cloud_sessions["second-session"] = {
            "access_token": "access-two",
            "refresh_token": "refresh-two",
            "expires_at": time.time() + 3600,
            "user_id": "user-2",
            "email": "other@example.com",
            "workspace": {
                "id": "33333333-3333-4333-8333-333333333333",
                "name": "Other Studio",
                "owner_id": "user-2",
            },
        }
        dash.srv._sync_cloud_job(job["id"], "second-session")
        updated = json.loads((dash.srv.store.job_dir(job["id"]) / "job.json").read_text(encoding="utf-8"))
        second_remote_job_id = updated["cloud_job_id"]
        assert updated["cloud_workspace_id"] == "33333333-3333-4333-8333-333333333333"
        assert updated["cloud_project_id"] == fake.projects[1]["id"]
        assert second_remote_job_id != first_remote_job_id
        assert fake.jobs[1]["id"] == second_remote_job_id
        assert any(
            row["job_id"] == second_remote_job_id
            and row["workspace_id"] == "33333333-3333-4333-8333-333333333333"
            for row in fake.clips
        )

        status, _headers, _body = dash.req("POST", "/api/cloud/signout", {}, cookie=cookie)
        assert status == 200 and fake.signed_out == ["access-test"]
        status, account = dash.json("GET", "/api/cloud", cookie=cookie)
        assert status == 200 and account["connected"] is False
    finally:
        stop(dash)


def test_cloud_signup_without_session_requires_email_confirmation(tmp_path, monkeypatch):
    dash = start(tmp_path, monkeypatch)

    class SignupCloud(FakeCloudClient):
        def sign_up(self, email, password, display_name=""):
            return {"user": {"id": "user-2", "email": email}, "session": None}

    dash.srv.cloud_client = SignupCloud()
    try:
        status, result = dash.json(
            "POST",
            "/api/cloud/signup",
            {"email": "new@example.com", "password": "a-long-test-password", "name": "New Creator"},
        )
        assert status == 202
        assert "confirm" in result["message"].lower()
    finally:
        stop(dash)


def test_cloud_auth_is_disabled_in_lan_mode(tmp_path, monkeypatch):
    dash = start(tmp_path, monkeypatch, lan=True)
    try:
        status, result = dash.json("GET", "/api/cloud")
        assert status == 200 and result["enabled"] is False
        status, result = dash.json(
            "POST",
            "/api/cloud/signin",
            {"email": "creator@example.com", "password": "a-long-test-password"},
        )
        assert status == 403 and "LAN mode" in result["error"]
    finally:
        stop(dash)
