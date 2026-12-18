"""Calling another feature's service without importing it at module load.

Features are built in parallel, so the package you call may not exist yet, and tests want to
swap it for a fake. Look the function up by its dotted path when you need it:

    from demarly.core import services

    message = await services.call("demarly.features.desk.service.append_message",
                                  tenant_id, thread_id, kind="result", body=text)

    if services.available("demarly.features.knowledge.service.search"): ...

`resolve` imports the module on first use and raises `ServiceUnavailable` when the module or the
function is missing. Tests replace a function with `demarly.testing.override_service(path, fake)`.
The paths and signatures are fixed in docs/build/SPEC.md §5.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from typing import Any

_OVERRIDES: dict[str, Any] = {}


class ServiceUnavailable(RuntimeError):
    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"Service {path} is not available: {reason}")
        self.path = path


def _module_exists(module_path: str) -> bool:
    if module_path in sys.modules:
        return True
    try:
        return importlib.util.find_spec(module_path) is not None
    except ModuleNotFoundError:  # a parent package is missing
        return False


def resolve(path: str) -> Any:
    """The object at a dotted path such as `demarly.features.desk.service.append_message`."""
    if path in _OVERRIDES:
        return _OVERRIDES[path]
    module_path, _, attribute = path.rpartition(".")
    if not module_path or not attribute:
        raise ValueError(f"not a dotted path to a function: {path!r}")
    if not _module_exists(module_path):
        raise ServiceUnavailable(path, f"module {module_path} does not exist in this build")
    module = importlib.import_module(module_path)  # real import errors propagate
    try:
        return getattr(module, attribute)
    except AttributeError:
        raise ServiceUnavailable(path, f"{module_path} has no attribute {attribute}") from None


def available(path: str) -> bool:
    try:
        resolve(path)
    except ServiceUnavailable:
        return False
    return True


async def call(path: str, *args: Any, **kwargs: Any) -> Any:
    """`await resolve(path)(*args, **kwargs)`."""
    return await resolve(path)(*args, **kwargs)
