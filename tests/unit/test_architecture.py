import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "src" / "securerag"
VECTOR_MODULES = {
    "vectorstore/secure_retriever.py",
    "vectorstore/setup.py",
    "vectorstore/writer.py",
}
pytestmark = pytest.mark.unit


def check_source(path: str, source: str) -> None:
    for node in ast.walk(ast.parse(source, filename=path)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            modules = [module, *(f"{module}.{alias.name}" for alias in node.names)]
        else:
            modules = []
        for module in modules:
            assert not (
                module.startswith("qdrant_client") and path not in VECTOR_MODULES
            ), f"{path}: raw Qdrant SDK import outside the vectorstore boundary"
            assert not (
                ("vectorstore.writer" in module or module in {"writer", ".writer"})
                and not path.startswith("worker/")
            ), f"{path}: only the worker can import the vector writer"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not (
                "/collections/" in node.value and path not in VECTOR_MODULES
            ), f"{path}: Qdrant collection HTTP access outside the vectorstore boundary"
            assert not (
                "/points/query" in node.value and path != "vectorstore/secure_retriever.py"
            ), f"{path}: Qdrant query outside SecureRetriever"


def test_architecture():
    for file in ROOT.rglob("*.py"):
        check_source(file.relative_to(ROOT).as_posix(), file.read_text(encoding="utf-8"))


@pytest.mark.parametrize("source", [
    "from qdrant_client import QdrantClient",
    "from securerag.vectorstore import writer",
    "from securerag.vectorstore.writer import VectorWriter",
    'url = "/collections/chunks/points/query"',
])
def test_architecture_rejects_bad_imports_and_routes(source):
    with pytest.raises(AssertionError):
        check_source("api/example.py", source)
