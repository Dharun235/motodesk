"""Point the store at a throwaway database before any motodesk module is imported."""

import os
import tempfile

os.environ["MOTODESK_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
for key in ("TWILIO_AUTH_TOKEN", "OWNER_PHONE", "STAFF_PHONE", "DASHBOARD_PASSWORD", "GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID"):
    os.environ[key] = ""  # set (empty) so the developer's .env can't leak into tests via load_dotenv
