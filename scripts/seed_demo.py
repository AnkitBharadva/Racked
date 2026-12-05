import os

from argon2 import PasswordHasher
from psycopg import connect

USERS = (
    ("acme", "alice", 3, ("hr",)),
    ("acme", "bob", 2, ("engineering",)),
    ("acme", "carol", 2, ("finance",)),
    ("acme", "dave", 4, ("exec", "finance")),
    ("acme", "eve", 1, ()),
    ("globex", "mallory", 3, ("hr",)),
)


def main() -> None:
    password = os.environ["DEMO_PASSWORD"]
    if not password:
        raise SystemExit("DEMO_PASSWORD is required")
    hasher = PasswordHasher()
    with connect(
        host="postgres",
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=5,
    ) as connection:
        for tenant, name, clearance, groups in USERS:
            role = {"alice": "uploader", "dave": "admin"}.get(name, "reader")
            connection.execute("INSERT INTO tenants VALUES (%s) ON CONFLICT DO NOTHING", (tenant,))
            connection.execute(
                """
                INSERT INTO users (tenant_id, user_id, username, password_hash, clearance, role)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, user_id) DO NOTHING
                """,
                (tenant, name, name, hasher.hash(password), clearance, role),
            )
            for group in groups:
                connection.execute(
                    "INSERT INTO groups VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (tenant, group),
                )
                connection.execute(
                    "INSERT INTO memberships VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (tenant, name, group),
                )
        connection.execute(
            """UPDATE users SET role = CASE user_id WHEN 'alice' THEN 'uploader' ELSE 'admin' END
               WHERE tenant_id = 'acme' AND user_id IN ('alice', 'dave') AND role = 'reader'""",
        )
    print("Demo tenants and users seeded.")


if __name__ == "__main__":
    main()
