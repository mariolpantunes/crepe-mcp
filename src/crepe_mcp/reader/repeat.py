"""Memory of the replies already given, so that an agent repeating a call is told so instead of looping.

A repeat is an identical reply of the same tool about the same file content, whatever the arguments were. The
second time the agent gets a short notice, later an error. `again=true` returns the reply in full (needed after the
agent's context was compacted). Entries expire after an idle time, so a long-lived server does not remember an
earlier conversation.
"""

from __future__ import annotations

import hashlib
import threading
import time

from crepe_mcp.reader.common import ReaderError

IDLE_SECONDS = 900.0

_SEEN: dict[tuple[str, str, str], tuple[int, float]] = {}
_LOCK = threading.Lock()

NOTICE = (
    "Same result as an earlier {tool} call: it is already in your context, so it is not sent again. Do not repeat "
    "it. Use that reply, ask for something else (another section, page or item, or an image of a page), or write "
    "your answer. Pass again=true only if the earlier reply is no longer in your context."
)


def check(tool: str, document: str, payload: str, again: bool = False) -> str | None:
    """None when the reply is new (or asked for again); the notice on the first repeat; ReaderError after that."""
    key = (document, tool, hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest())
    now = time.monotonic()
    with _LOCK:
        for old in [k for k, (_, when) in _SEEN.items() if now - when > IDLE_SECONDS]:
            del _SEEN[old]
        count = 0 if again else _SEEN.get(key, (0, now))[0]
        _SEEN[key] = (count + 1, now)
    if count == 0:
        return None
    notice = NOTICE.format(tool=tool)
    if count == 1:
        return notice
    raise ReaderError(f"Repeated {count + 1} times. {notice}")


def forget(document: str) -> None:
    """Forget what was sent about one document."""
    with _LOCK:
        for key in [k for k in _SEEN if k[0] == document]:
            del _SEEN[key]


def reset() -> None:
    """Forget everything (tests)."""
    with _LOCK:
        _SEEN.clear()
