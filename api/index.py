import os
import sys

TESTS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "saas_core", "saas_core", "tests")
)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from dev_server import SaasDevHandler  # noqa: E402


class handler(SaasDevHandler):
    """Vercel Python serverless entrypoint."""
    pass
