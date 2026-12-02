"""uvicorn entry point: KIOSK_MASTER_TOKEN, and optionally KIOSK_DB, KIOSK_PUBLIC_URL and GROQ_API_KEY."""
import os

from .app import create_app

app = create_app(os.environ.get("KIOSK_DB", "kiosk.db"))
