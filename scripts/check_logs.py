import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

MARKERS = re.compile(
    r"\b(?:synthetic[- ]canary[- ]\d+|canary[- ,]+(?:"
    r"public|hr|eng|fin|exec|ord|data)[- ,]+[\w-]+|gsk_[a-z0-9]{20,}|"
    r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{12,})\b",
    flags=re.IGNORECASE,
)
NAMES = {
    "GROQ_API_KEY", "POSTGRES_PASSWORD", "RAG_API_PASSWORD", "RAG_INGEST_PASSWORD",
    "DEMO_PASSWORD", "FALKORDB_PASSWORD", "QDRANT_API_KEY", "JWT_SECRET",
}


def flagged_lines(logs: str, secrets: set[str]) -> int:
    return sum(
        any(value in line for value in secrets if value) or MARKERS.search(line) is not None
        for line in map(unquote, logs.splitlines())
    )


def configured_secrets(compose: list[str]) -> set[str]:
    files = [Path(".env"), Path(".env.example")]
    files.extend(Path(value) for flag, value in zip(compose, compose[1:], strict=False)
                 if flag == "--env-file")
    values = {os.environ.get(name, "") for name in NAMES}
    for source in files:
        if source.is_file():
            for line in source.read_text(encoding="utf-8-sig").splitlines():
                name, _, value = line.strip().partition("=")
                if name in NAMES:
                    values.add(value.strip().strip("'\""))
    return values


def main(compose: list[str]) -> None:
    process = subprocess.run(
        [*compose, "logs", "--no-color"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=45, check=False,
    )
    if process.returncode:
        raise SystemExit("Could not capture Compose logs for scanning.")
    logs = process.stdout + process.stderr
    if not logs.strip():
        raise SystemExit("Compose returned no logs for scanning.")
    count = flagged_lines(logs, configured_secrets(compose))
    if count:
        raise SystemExit(f"Log scan flagged {count} lines. Matched values are withheld.")
    print(f"Log scan passed for {len(logs.splitlines())} lines.")


if __name__ == "__main__":
    main(sys.argv[1:])
