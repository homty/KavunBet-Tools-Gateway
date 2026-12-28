"""Run against a fresh local Gateway and disposable Auth integration database.

Seed the database via TestPostgresAuth first. Start Auth with LOGIN_MAX_ATTEMPTS=2
and LOGIN_LOCK_DURATION=2s. Run with python3 tests/login.py [gateway-port].
"""
import http.client
import json
import sys
import time
import unittest


PORT = int(sys.argv.pop(1)) if len(sys.argv) > 1 else 3000


class LoginFlow(unittest.TestCase):
    def request(self, method, path, status, body=None, token=None):
        headers = {"Content-Type": "application/json", "Host": "localhost"}
        if token:
            headers["Authorization"] = "Bearer " + token
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
        try:
            conn.request(method, "/api/v1/auth/" + path, body, headers)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, path)
            self.assertTrue(response.getheader("X-Request-ID"))
            if status == 429:
                self.assertEqual(response.getheader("Retry-After"), "6")
            self.assertEqual(response.headers.get_content_type(), "application/json")
            if status == 405:
                self.assertEqual(response.getheader("Allow"), "GET" if path == "me" else "POST")
            if path == "me" and status == 401:
                self.assertEqual(response.getheader("WWW-Authenticate"), "Bearer")
            payload = json.loads(data)
            if status >= 400:
                self.assertTrue(payload["error"]["code"])
                self.assertTrue(payload["error"]["message"])
            return payload
        finally:
            conn.close()

    def test_login(self):
        for path, allowed in (("login", "POST"), ("register", "POST"), ("me", "GET")):
            for method in ("GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
                if method != allowed:
                    self.request(method, path, 405)
        self.request("GET", "unknown", 404)
        self.request("POST", "login", 413, "x" * 4097)
        self.request("GET", "me", 401)
        self.request("GET", "me", 401, token="invalid")
        self.request("POST", "register", 401)

        def login(password, status):
            body = json.dumps({"username": "dev", "password": password})
            return self.request("POST", "login", status, body)

        failure = login("wrong", 401)
        self.assertEqual(login("wrong", 401), failure)
        self.assertEqual(login("password", 401), failure)
        time.sleep(2.2)
        token = login("password", 200)["access_token"]
        self.assertEqual(self.request("GET", "me", 200, token=token)["role"], "developer")
        self.request("POST", "register", 403, token=token)
        # Allow the first five requests from idle, then reject at the gateway.
        login("password", 200)
        login("password", 429)


if __name__ == "__main__":
    unittest.main()
