from pydantic import BaseModel, SecretStr

COLLECTION = "chunks"
DENSE_VECTORS = {"bge_dense": 1024, "nomic_dense": 768}
SPARSE_VECTOR = "bge_sparse"


class ScopedToken(BaseModel):
    scope: dict[str, str]
    token: SecretStr
