# Dependency audit

## Phase 12 baseline

On December 10, 2026, `pip-audit` 2.10.1 queried PyPI advisories for the installed
Python distributions in the cached demonstration containers. The audit inventoried
47 API packages, 97 worker packages, and 45 frontend packages. It found the package
groups below. The scanner can count aliases for the same advisory separately.

| Affected package | Installed | Image | Highest fix version listed in findings |
| --- | --- | --- | --- |
| `python-multipart` | 0.0.22 | API | 0.0.31 |
| `starlette` | 0.50.0 | API | 1.3.1 |
| `streamlit` | 1.52.1 | Frontend | 1.54.0 |
| `pillow` | 12.3.0 | Frontend | 13.0.0 |
| `pip` | 24.0 | All three | 26.2 |
| `setuptools` | 79.0.1 | All three | 84.1.0 |
| `wheel` | 0.45.1 | All three | 0.46.2 |

The audit did not resolve the local `securerag` distribution or the worker's
local-version `torch` and `torchvision` builds through PyPI. Base-image packages,
native binaries, and model artifacts need their own scan. The results describe
the tested images. A fresh build can resolve a different transitive dependency set.

These baseline findings blocked a public deployment.

To reproduce the Python portion against a running service, export its installed
distribution names and versions with `importlib.metadata.distributions()` and
audit that manifest using `pip-audit --no-deps --disable-pip -r requirements.txt`.
[pip-audit](https://github.com/pypa/pip-audit)

## December 12 rebuild

The API now pins FastAPI 0.166.0, Starlette 1.10.0, and python-multipart
0.0.34. The frontend pins Streamlit 1.68.0, Pillow 13.0.0, and Requests
2.34.2. The three runtime images use pip 26.3.1, setuptools 84.2.1, and
wheel 0.46.2. All three rebuilt successfully and passed `pip check`.

PyPI reported zero advisories among the packages it could resolve in each
rebuilt image. The inventories contained 48 API, 43 frontend, and 97 worker
packages. PyPI skipped `securerag` and the worker's `torch` and `torchvision`
CPU wheels. A separate lookup of their upstream versions flagged two PyTorch
2.10.0 advisories. The CPU wheel upgrade, native package audit, and full
model-enabled regression remain release work.
[PYSEC-2026-139](https://osv.dev/vulnerability/PYSEC-2026-139) ·
[PYSEC-2025-194](https://github.com/advisories/GHSA-rrmf-rvhw-rf47)

The upstream PyPI candidates `torch==2.13.0` and `torchvision==0.28.0`
returned zero known advisories. TorchVision's release metadata requires
Torch 2.13.0. The corresponding CPU wheels still need worker verification.
