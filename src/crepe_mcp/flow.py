"""Shared pieces of the served tools: errors an agent can act on, batches of edits, a question before deleting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import wraps
from typing import Any

from fastmcp.exceptions import ToolError


def agent_errors[F: Callable[..., Any]](func: F) -> F:
    """Report problems the agent can fix as tool errors whose message says what to do."""

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except (ValueError, LookupError, OSError, RuntimeError) as error:
            raise ToolError(str(error)) from error

    return wrapper  # type: ignore[return-value]


def apply_edits[E, R](edits: Sequence[E], apply: Callable[[E], R]) -> list[R]:
    """Apply edits in order and stop at the first failure, saying which ones were already applied."""
    applied: list[R] = []
    for number, edit in enumerate(edits):
        try:
            applied.append(apply(edit))
        except (ValueError, LookupError, OSError) as error:
            raise ToolError(
                f"Edit {number} failed: {error}. Edits 0..{number - 1} were applied; send only the rest."
                if number
                else f"Edit 0 failed, nothing was applied: {error}"
            ) from error
    return applied


def need[T](value: T | None, message: str) -> T:
    """The value, or ToolError with what to pass."""
    if value is None:
        raise ToolError(message)
    return value


def confirmed(confirm: bool, what: str) -> None:
    if not confirm:
        raise ToolError(f"This deletes {what} and cannot be undone: pass confirm=true if that is wanted.")
