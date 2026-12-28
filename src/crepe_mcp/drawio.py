"""draw.io diagram export utilities for the CREPE MCP server.

export_drawio runs draw.io headlessly to export a diagram file.

Also exports two helpers used by linter.py:
  try_decode_compressed — base64+deflate decode for compressed diagram XML.
  read_drawio_bytes     — read raw XML from a plain or zip-compressed .drawio file.

Environment variables:
  CREPE_DRAWIO_PATH — path to the draw.io binary (native installs only).
      If unset, the server auto-detects the binary on PATH, the macOS app
      bundle, or the Flatpak com.jgraph.drawio.desktop package.
      Flatpak installs do not need this variable set.
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import sys
import urllib.parse
import zipfile
import zlib

# ---------------------------------------------------------------------------
# Shared helpers (also imported by linter.py — canonical home)
# ---------------------------------------------------------------------------


def try_decode_compressed(text: str) -> str | None:
    """Try to base64-decode and zlib-decompress draw.io diagram text content.

    draw.io compresses diagram content as:
        base64(deflate(encodeURIComponent(xml)))
    Returns the decoded XML string on success, None if the text is not
    compressed data or decoding fails for any reason.
    """
    try:
        decoded_bytes = base64.b64decode(text)
        try:
            xml_bytes = zlib.decompress(decoded_bytes, -15)  # raw deflate
        except zlib.error:
            xml_bytes = zlib.decompress(decoded_bytes)  # standard zlib
        return urllib.parse.unquote(xml_bytes.decode("utf-8"))
    except Exception:
        return None


def read_drawio_bytes(path: str) -> bytes:
    """Read raw XML bytes from a .drawio file (plain XML or zip-compressed).

    Raises OSError / zipfile.BadZipFile / ValueError on failure.
    """
    with open(path, "rb") as f:
        header = f.read(4)
        f.seek(0)
        raw = f.read()

    # ZIP magic bytes: PK\x03\x04
    if header[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
            xml_names = [n for n in names if n.endswith(".xml") or n.endswith(".drawio")]
            if not xml_names:
                xml_names = names[:1] if names else []
            if not xml_names:
                raise ValueError(f"No XML entry found in zip archive. Contents: {names}")
            return zf.read(xml_names[0])

    return raw


# ---------------------------------------------------------------------------
# Internal: draw.io discovery
# ---------------------------------------------------------------------------


def find_drawio() -> list[str] | None:
    """Return the command prefix to invoke draw.io headlessly, or None.

    Uses `which` (shutil.which) to discover `drawio` or `draw.io` on PATH,
    standard SlackBuild/Unix paths (/opt/drawio/drawio), macOS app bundle,
    or a verified active Flatpak installation.
    """
    # 1. Check explicit override if set and valid executable
    override = os.environ.get("CREPE_DRAWIO_PATH", "").strip()
    if override and os.path.isfile(override) and os.access(override, os.X_OK):
        if "com.jgraph.drawio.desktop" in override or "flatpak" in override:
            if shutil.which("flatpak"):
                try:
                    res = subprocess.run(
                        ["flatpak", "info", "com.jgraph.drawio.desktop"],
                        capture_output=True,
                        timeout=5,
                    )
                    if res.returncode == 0:
                        return ["flatpak", "run", "--filesystem=host", "--filesystem=/tmp", "com.jgraph.drawio.desktop"]
                except Exception:
                    pass
        else:
            return [override]

    # 2. Use which to find native drawio / draw.io on PATH
    for binary in ("drawio", "draw.io"):
        found = shutil.which(binary)
        if found:
            return [found]

    # 3. Check standard SlackBuild / Unix binary paths
    for opt_path in ("/opt/drawio/drawio", "/opt/draw.io/drawio", "/usr/local/bin/drawio", "/usr/bin/drawio"):
        if os.path.isfile(opt_path) and os.access(opt_path, os.X_OK):
            return [opt_path]

    # 4. macOS app bundle
    macos_path = "/Applications/draw.io.app/Contents/MacOS/draw.io"
    if os.path.isfile(macos_path) and os.access(macos_path, os.X_OK):
        return [macos_path]

    # 5. Flatpak (if actively installed)
    if sys.platform.startswith("linux") and shutil.which("flatpak"):
        try:
            result = subprocess.run(
                ["flatpak", "info", "com.jgraph.drawio.desktop"],
                capture_output=True,
                timeout=5,
            )
            if result.returncode == 0:
                return [
                    "flatpak",
                    "run",
                    "--filesystem=host",
                    "--filesystem=/tmp",
                    "com.jgraph.drawio.desktop",
                ]
        except Exception:
            pass

    return None


def _drawio_not_found_error() -> str:
    """Return a human-readable error string explaining why draw.io was not found."""
    override = os.environ.get("CREPE_DRAWIO_PATH", "").strip()
    if override:
        if not os.path.isfile(override):
            return (
                f"CREPE_DRAWIO_PATH is set to {override!r} but that path does not exist. "
                "Update the variable to point at the draw.io executable."
            )
        if not os.access(override, os.X_OK):
            return f"CREPE_DRAWIO_PATH is set to {override!r} but the file is not executable. Run: chmod +x " + override
    return (
        "draw.io not found. Install it natively (e.g. via your package manager "
        "or https://github.com/jgraph/drawio-desktop/releases), via the macOS "
        "app bundle, or via Flatpak: "
        "`flatpak install flathub com.jgraph.drawio.desktop`. "
        "Optionally set CREPE_DRAWIO_PATH to the binary path."
    )


def _display_env() -> dict[str, str]:
    """Return an env dict with a best-effort DISPLAY/WAYLAND_DISPLAY set.

    draw.io (Electron) needs a display even for headless export. If neither
    DISPLAY nor WAYLAND_DISPLAY is already set in the environment, fall back
    to ':0' so the call does not fail immediately on a bare server. The
    Flatpak sandbox provides its own virtual display and ignores this.
    """
    env = os.environ.copy()
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        env["DISPLAY"] = ":0"
    return env


# ---------------------------------------------------------------------------
# Public: export
# ---------------------------------------------------------------------------

_VALID_FORMATS = {"pdf", "png", "jpg", "svg", "xml", "html"}


def export_drawio(
    input_path: str,
    output_path: str,
    output_format: str = "png",
    page_index: int = 1,
    all_pages: bool = False,
    transparent: bool = True,
    scale: float = 1.0,
    border: int = 0,
    embed_diagram: bool = False,
    timeout: int = 60,
) -> dict:
    """Export a .drawio/.xml file using draw.io headlessly.

    Returns the output path, format and size; raises ValueError for a wrong request and RuntimeError when draw.io
    is missing or fails.
    """
    # --- Validate inputs ---
    if output_format not in _VALID_FORMATS:
        raise ValueError(f"output_format must be one of {sorted(_VALID_FORMATS)}, got {output_format!r}")
    if not os.path.isabs(input_path):
        raise ValueError(f"input_path must be absolute, got {input_path!r}")
    if not os.path.isabs(output_path):
        raise ValueError(f"output_path must be absolute, got {output_path!r}")
    if not os.path.isfile(input_path):
        raise ValueError(f"input_path not found: {input_path!r}")

    if not all_pages and page_index < 1:
        raise ValueError(f"page_index must be >= 1, got {page_index}")

    cmd_prefix = find_drawio()
    if cmd_prefix is None:
        raise RuntimeError(_drawio_not_found_error())

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    cmd = cmd_prefix + [
        "--export",
        "--format",
        output_format,
        "--output",
        output_path,
        "--border",
        str(border),
    ]
    if all_pages:
        cmd.append("--all-pages")
    else:
        cmd += ["--page-index", str(page_index)]
    if transparent:
        cmd.append("--transparent")
    if scale != 1.0:
        cmd += ["--scale", str(scale)]
    if embed_diagram:
        cmd.append("--embed-diagram")
    cmd.append(input_path)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_display_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"draw.io timed out after {timeout}s") from exc
    except OSError as exc:
        raise RuntimeError(f"Failed to launch draw.io: {exc}") from exc

    if result.returncode != 0:
        raise RuntimeError(f"draw.io export failed (exit {result.returncode}):\n{result.stderr.strip()}")

    if not os.path.isfile(output_path):
        raise RuntimeError(f"draw.io did not produce the expected output: {output_path!r}")

    return {
        "success": True,
        "output_path": output_path,
        "output_format": output_format,
        "size_bytes": os.path.getsize(output_path),
    }
