"""Vercel entry point: the FastAPI app as a Python serverless function.

Every request is routed here (see ``vercel.json``), the browser app's files
included, so the sign-in check (SPARRING_ACCESS_CODE) and the role barrier
cover everything. Vercel's own static output (``public/``) holds only
robots.txt.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sparring_partner.api import app  # noqa: E402,F401
