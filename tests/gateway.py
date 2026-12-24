"""Run against a fresh local gateway with a healthy, disposable Go Auth backend."""
import http.client
import json
import sys
import time
import unittest

PORT = int(sys.argv.pop(1)) if len(sys.argv) > 1 else 3000


class Gateway(unittest.TestCase):
    def request(self, path, status, method="GET", host="localhost", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        try:
            conn.request(method, path, headers={"Host": host, **headers})
            r = conn.getresponse()
            data = r.read()
            self.assertEqual(r.status, status, path)
            self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
            self.assertEqual(r.getheader("Cache-Control"), "no-store")
            self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
            self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
            self.assertEqual(len(r.getheader("X-Request-ID")), 32)
            if status == 429:
                self.assertEqual(r.getheader("Retry-After"), "1")
            else:
                self.assertIsNone(r.getheader("Retry-After"))
            if status == 405:
                self.assertEqual(r.getheader("Allow"), "GET, HEAD")
            if method == "HEAD":
                self.assertFalse(data)
            return data
        finally:
            conn.close()

    def test_gateway(self):
        for path in ("/health", "/health/auth", "/ready/auth"):
            self.request(path, 405, "POST")
            self.request(path, 200, "HEAD")
        self.request("/health", 200, host="unknown.example")
        self.request("/ready/auth", 404, host="unknown.example")
        self.assertEqual(json.loads(self.request("/health/auth", 200))["status"], "UP")
        for _ in range(3):
            self.assertEqual(json.loads(self.request("/ready/auth", 200))["status"], "READY")
        self.request("/ready/auth", 429)
        self.request("/health", 200)
        time.sleep(0.65)
        self.request("/ready/auth", 200)
        for i in range(12):
            self.request("/api/v1/auth/me", 401 if i < 11 else 429,
                         **{"X-Forwarded-For": f"192.0.2.{i+1}"})
        time.sleep(0.3)
        self.request("/api/v1/auth/me", 401)


if __name__ == "__main__":
    unittest.main()
