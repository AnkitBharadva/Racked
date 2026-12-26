import argparse
import getpass
import json
import mimetypes
import os
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description="Queue a document, image, or audio file.")
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    username = os.getenv("INGEST_USERNAME") or input("Uploader username: ")
    password = os.getenv("INGEST_PASSWORD") or getpass.getpass("Uploader password: ")
    classification = os.getenv("INGEST_CLASSIFICATION") or input("Classification: ")
    groups = os.getenv("INGEST_GROUPS", "[]")
    users = os.getenv("INGEST_USERS", "[]")
    if not json.loads(groups) and not json.loads(users):
        parser.error("Set INGEST_GROUPS or INGEST_USERS to a JSON array with a grant")
    with httpx.Client(
        base_url=os.getenv("INGEST_API_URL", "http://127.0.0.1:8000"),
        timeout=30, trust_env=False,
    ) as client:
        login = client.post("/auth/login", json={"username": username, "password": password})
        login.raise_for_status()
        token = login.json()["access_token"]
        with args.file.open("rb") as source:
            response = client.post(
                "/ingest",
                headers={"Authorization": f"Bearer {token}"},
                data={"classification": classification, "allowed_groups": groups,
                      "allowed_users": users},
                files={"file": (args.file.name, source, mimetypes.guess_type(args.file.name)[0])},
            )
        response.raise_for_status()
        print(response.json()["job_id"])


if __name__ == "__main__":
    main()
