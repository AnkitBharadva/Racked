"""Stop and restore one dependency at a time in a running demo Compose project."""

import subprocess
import sys


def main(compose):
    def run(*args, capture=False):
        result = subprocess.run([*compose, *args], capture_output=capture, text=True, check=True)
        return result.stdout.split() if capture else []

    running = run("ps", "--services", "--status", "running", capture=True)
    vision = next((service for service in ("vlm-fallback", "vlm") if service in running), None)
    if not {"api", "qdrant", "falkordb", "worker"}.issubset(running) or not vision:
        raise SystemExit("The demo stack, including a local vision service, must be running.")
    probes = (
        (vision, "pdf-leakage", "/checks/check_images.py", "--failure-only"),
        ("qdrant", "retrieval-leakage", "/checks/faults.py", "qdrant"),
        ("falkordb", "graph-leakage", "/checks/faults.py", "falkordb"),
    )
    for service, runner, script, option in probes:
        run("stop", "--timeout", "10", service)
        try:
            run("run", "--rm", "--no-deps", "-T", runner, "python", script, option)
        finally:
            run("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "240",
                service)
    run("run", "--rm", "--no-deps", "-T", "retrieval-leakage",
        "python", "/checks/faults.py", "groq")
    print("Dependency outages passed for local vision, Qdrant, FalkorDB, and mock Groq.")


if __name__ == "__main__":
    main(sys.argv[1:])
