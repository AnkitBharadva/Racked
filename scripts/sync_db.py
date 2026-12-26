import getpass
import os

import httpx


def main() -> None:
    username = os.getenv("INGEST_USERNAME") or input("Admin username: ")
    password = os.getenv("INGEST_PASSWORD") or getpass.getpass("Admin password: ")
    with httpx.Client(
        base_url=os.getenv("INGEST_API_URL", "http://127.0.0.1:8000"),
        timeout=30, trust_env=False,
    ) as client:
        response = client.post("/auth/login", json={"username": username, "password": password})
        response.raise_for_status()
        token = response.json()["access_token"]
        job = client.post(
            "/ingest/db", headers={"Authorization": f"Bearer {token}"},
            json={"table": "orders", "rule_id": "region_group_map"},
        )
        job.raise_for_status()
        print(job.json()["job_id"])


if __name__ == "__main__":
    main()
