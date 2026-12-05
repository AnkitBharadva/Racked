from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

Mode = Literal["primary", "fallback"]


class SparseVector(BaseModel):
    indices: list[int]
    values: list[float]


@dataclass(frozen=True)
class VectorSet:
    bge_dense: list[float]
    bge_sparse: SparseVector
    nomic_dense: list[float]

    def as_qdrant(self) -> dict[str, object]:
        return {
            "bge_dense": self.bge_dense,
            "bge_sparse": self.bge_sparse.model_dump(),
            "nomic_dense": self.nomic_dense,
        }


@dataclass(frozen=True)
class QueryVectors:
    mode: Mode
    dense: list[float]
    sparse: SparseVector | None = None

    @property
    def dense_name(self) -> Literal["bge_dense", "nomic_dense"]:
        return "bge_dense" if self.mode == "primary" else "nomic_dense"
