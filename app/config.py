"""Runtime configuration from environment variables (12-factor). No secrets in code."""
import os
from pathlib import Path

DATABASE_URL = os.environ.get("IGR_DATABASE_URL", "postgresql://postgres@localhost:5432/igr")
# Ed25519 private key used to sign receipts (PEM). Generated on first run if missing.
# In production keep it in an HSM/KMS or at least a root-only file, and back it up.
RECEIPT_KEY_PATH = Path(os.environ.get("IGR_RECEIPT_KEY", str(Path(__file__).resolve().parent.parent / "keys" / "receipt_ed25519.pem")))
# Shared token the USSD aggregator must send (also restrict by source IP at the proxy).
USSD_TOKEN = os.environ.get("IGR_USSD_TOKEN", "change-me-ussd")
# Max clock skew allowed on signed provider webhooks.
WEBHOOK_MAX_SKEW_SECONDS = int(os.environ.get("IGR_WEBHOOK_MAX_SKEW", "900"))
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db"
