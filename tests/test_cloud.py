import json
import unittest
from urllib.parse import urlparse

from streamclipper.cloud import CloudConfig, CloudError, SupabaseClient


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class CloudClientTests(unittest.TestCase):
    def setUp(self):
        self.responses = []
        self.requests = []

        def opener(request, timeout):
            self.requests.append((request, timeout))
            return FakeResponse(self.responses.pop(0))

        self.client = SupabaseClient(
            CloudConfig("https://example.supabase.co", "sb_publishable_test"),
            opener=opener,
        )

    def test_sign_in_uses_password_grant_and_publishable_key(self):
        self.responses.append({"access_token": "jwt", "refresh_token": "refresh"})
        result = self.client.sign_in("creator@example.com", "long-password")
        req, timeout = self.requests[-1]
        self.assertEqual(result["access_token"], "jwt")
        self.assertEqual(urlparse(req.full_url).path, "/auth/v1/token")
        self.assertIn("grant_type=password", req.full_url)
        self.assertEqual(req.get_header("Apikey"), "sb_publishable_test")
        self.assertEqual(json.loads(req.data)["email"], "creator@example.com")
        self.assertEqual(timeout, 20.0)

    def test_create_workspace_resolves_user_and_uses_rls_token(self):
        self.responses.extend([
            {"id": "user-1"},
            [{"id": "11111111-1111-4111-8111-111111111111", "name": "My Studio"}],
        ])
        result = self.client.create_workspace("user-jwt", "My Studio")
        self.assertEqual(result["id"], "11111111-1111-4111-8111-111111111111")
        user_req, _ = self.requests[-2]
        create_req, _ = self.requests[-1]
        self.assertEqual(user_req.get_header("Authorization"), "Bearer user-jwt")
        self.assertEqual(create_req.get_header("Authorization"), "Bearer user-jwt")
        self.assertEqual(json.loads(create_req.data)["owner_id"], "user-1")
        self.assertEqual(create_req.get_header("Prefer"), "return=representation")

    def test_update_job_rejects_unapproved_columns(self):
        with self.assertRaises(CloudError):
            self.client.update_job("jwt", "job-1", {"created_by": "attacker"})

    def test_storage_path_is_scoped_and_encoded(self):
        self.responses.append({"Key": "vfab-private/11111111-1111-4111-8111-111111111111/a%20b.mp4"})
        self.client.upload_asset(
            "jwt", "11111111-1111-4111-8111-111111111111", "a b.mp4", b"video",
            content_type="video/mp4",
        )
        req, _ = self.requests[-1]
        self.assertTrue(req.full_url.endswith("/storage/v1/object/vfab-private/11111111-1111-4111-8111-111111111111/a%20b.mp4"))
        self.assertEqual(req.data, b"video")
        self.assertEqual(req.get_header("X-upsert"), "false")

    def test_storage_rejects_parent_path(self):
        with self.assertRaises(CloudError):
            self.client.upload_asset("jwt", "11111111-1111-4111-8111-111111111111", "../private.mp4", b"x")

    def test_sign_up_requires_minimum_password_length(self):
        with self.assertRaises(CloudError):
            self.client.sign_up("creator@example.com", "short")

    def test_sign_out_uses_authenticated_session(self):
        self.responses.append({})
        self.client.sign_out("user-jwt")
        req, _ = self.requests[-1]
        self.assertEqual(req.get_method(), "POST")
        self.assertTrue(req.full_url.endswith("/auth/v1/logout"))
        self.assertEqual(req.get_header("Authorization"), "Bearer user-jwt")

    def test_list_projects_filters_by_workspace_and_uses_user_token(self):
        self.responses.append([{"id": "project-1"}])
        result = self.client.list_projects(
            "user-jwt", "11111111-1111-4111-8111-111111111111"
        )
        req, _ = self.requests[-1]
        self.assertEqual(result[0]["id"], "project-1")
        self.assertIn("workspace_id=eq.", req.full_url)
        self.assertEqual(req.get_header("Authorization"), "Bearer user-jwt")

    def test_reject_invalid_workspace_id_before_storage_call(self):
        with self.assertRaises(CloudError):
            self.client.upload_asset("jwt", "not-a-uuid", "clip.mp4", b"x")
        self.assertEqual(self.requests, [])

    def test_reject_oversized_asset_before_storage_call(self):
        with self.assertRaises(CloudError):
            self.client.upload_asset(
                "jwt", "11111111-1111-4111-8111-111111111111",
                "clip.mp4", b"x" * (50 * 1024 * 1024 + 1)
            )
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
