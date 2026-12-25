"""Provision local development keys once. Never overwrite an existing .env."""
from pathlib import Path
import secrets

if __name__ == "__main__":
    template = Path(".env.example").read_text(encoding="utf8")
    with Path(".env").open("x", encoding="utf8") as config:
        config.write(template.replace("JWT_SECRET=", "JWT_SECRET=" + secrets.token_hex(32))
                     .replace("PAYMENT_WEBHOOK_SECRET=", "PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test")
                     .replace("ENABLE_EVAL_ACTORS=false", "ENABLE_EVAL_ACTORS=true"))
    print("Created .env for synthetic data only. Use python -m tomato to start.")
