"""Shared pieces of the task-level tools: run one operation, report a batch, ask before deleting."""

from __future__ import annotations

from typing import Any

from fastmcp.exceptions import ToolError


def done(result: dict[str, Any]) -> dict[str, Any]:
    """The result of an operation, or ToolError when it reports a failure."""
    if result.get("success") is False:
        raise ToolError(str(result.get("error") or result))
    return result


def apply_edits(edits: list[Any], apply: Any) -> list[dict[str, Any]]:
    """Apply edits in order and stop at the first failure, saying which ones were already applied."""
    applied: list[dict[str, Any]] = []
    for number, edit in enumerate(edits):
        try:
            applied.append(done(apply(edit)))
        except (ToolError, ValueError, IndexError, KeyError) as error:
            raise ToolError(
                f"Edit {number} failed: {error}. Edits 0..{number - 1} were applied; send only the rest."
                if number
                else f"Edit 0 failed, nothing was applied: {error}"
            ) from error
    return applied


def need(value: Any, message: str) -> Any:
    """The value, or ToolError with what to pass."""
    if value is None:
        raise ToolError(message)
    return value


def confirmed(confirm: bool, what: str) -> None:
    if not confirm:
        raise ToolError(f"This deletes {what} and cannot be undone: pass confirm=true if that is wanted.")
