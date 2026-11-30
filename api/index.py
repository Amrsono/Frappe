import os
import sys
import urllib.parse

TESTS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "saas_core", "saas_core", "tests")
)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from dev_server import SaasDevHandler  # noqa: E402


class handler(SaasDevHandler):
    """Vercel Python serverless entrypoint."""

    def _restore_vercel_path(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        if "__vercel_path" in params:
            orig_path = params.pop("__vercel_path")[0] or "/"
            if not orig_path.startswith("/"):
                orig_path = "/" + orig_path
            remaining_qs = urllib.parse.urlencode(params, doseq=True)
            self.path = f"{orig_path}?{remaining_qs}" if remaining_qs else orig_path

    def do_HEAD(self):
        self._restore_vercel_path()
        return super().do_HEAD()

    def do_GET(self):
        self._restore_vercel_path()
        return super().do_GET()

    def do_POST(self):
        self._restore_vercel_path()
        return super().do_POST()
