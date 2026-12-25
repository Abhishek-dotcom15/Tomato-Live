"""Run one HTTP process, or mint a short-lived operator JWT locally."""
import os
import sys

from dotenv import load_dotenv

from .auth import issue, validate_settings


def main():
    load_dotenv()
    validate_settings()
    if sys.argv[1:] == ["admin-token"]:
        print(issue("operator", "admin", "ops"))
    elif not sys.argv[1:]:
        import uvicorn
        uvicorn.run("tomato.api:app", host=os.getenv("HOST", "127.0.0.1"),
                    port=int(os.getenv("PORT", "8000")), access_log=False)
    else:
        raise SystemExit("Usage: python -m tomato [admin-token]")


if __name__ == "__main__":
    main()
