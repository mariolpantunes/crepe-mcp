"""Converts compiled presentation artifacts (PDF or PPTX) to PNG sequences
for visual validation by the agent.

PDF  → PNG  uses pymupdf  (pure Python, pip install pymupdf).
PPTX → PNG  uses LibreOffice headless (PPTX -> PDF -> pymupdf). LibreOffice
             is required on every platform, with no fallback.

Environment variables (all prefixed CREPE_):
  CREPE_LIBREOFFICE_PATH — path to a LibreOffice/soffice executable.
      Overrides auto-detection (PATH, macOS app bundle, Flatpak on Linux).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pymupdf

try:
    import fcntl
except ImportError:  # not a POSIX system
    fcntl = None


def find_libreoffice() -> list[str] | None:
    """Return the command prefix to invoke LibreOffice headless, or None.

    Checks (in order): CREPE_LIBREOFFICE_PATH override, `soffice`/`libreoffice`
    on PATH, the macOS app bundle, and — Linux only — a Flatpak install of
    org.libreoffice.LibreOffice. Mirrors install.py's find_headless_browser().
    """
    override = os.environ.get("CREPE_LIBREOFFICE_PATH", "").strip()
    if override:
        if "org.libreoffice.LibreOffice" in override or "flatpak" in override:
            return ["flatpak", "run", "--filesystem=host", "--filesystem=/tmp", "org.libreoffice.LibreOffice"]
        if os.path.isfile(override) and os.access(override, os.X_OK):
            return [override]

    for binary in ("soffice", "libreoffice"):
        found = shutil.which(binary)
        if found:
            return [found]

    macos_path = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if os.path.isfile(macos_path) and os.access(macos_path, os.X_OK):
        return [macos_path]

    if sys.platform.startswith("linux") and shutil.which("flatpak"):
        try:
            result = subprocess.run(
                ["flatpak", "info", "org.libreoffice.LibreOffice"],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                # Flatpak gives every app a private tmpfs for /tmp regardless of
                # --filesystem=host (host does not imply /tmp) -- both flags are
                # needed since presentation workdirs live under the system tempdir
                # but output_path/output_dir can point anywhere on the host.
                return [
                    "flatpak",
                    "run",
                    "--filesystem=host",
                    "--filesystem=/tmp",
                    "org.libreoffice.LibreOffice",
                ]
        except Exception:
            pass

    return None


@contextmanager
def _one_libreoffice_at_a_time() -> Iterator[None]:
    """Wait for the conversions of other processes: LibreOffice instances that start together end without an error
    and without a file, even with a profile each."""
    if fcntl is None:
        yield
        return
    with open(Path(tempfile.gettempdir()) / f"crepe_libreoffice_{os.getuid()}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def office_convert(cmd_prefix: list[str], source: str, output_dir: str, target: str, timeout: int = 120) -> str:
    """Convert an Office file to `<output_dir>/<name>.<target>` (pdf, docx, xlsx, ...) with LibreOffice headless."""
    with _one_libreoffice_at_a_time(), tempfile.TemporaryDirectory(prefix="crepe_lo_") as profile_dir:
        # -env:UserInstallation isolates this invocation from any running LibreOffice instance or leftover lock
        cmd = cmd_prefix + [
            f"-env:UserInstallation=file://{profile_dir}",
            "--headless",
            "--convert-to",
            target,
            "--outdir",
            output_dir,
            source,
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"LibreOffice timed out converting {os.path.basename(source)!r} to {target}") from exc
        if result.returncode != 0:
            raise RuntimeError(f"LibreOffice failed to convert document to {target}:\n{result.stderr.strip()}")

    base = os.path.splitext(os.path.basename(source))[0]
    converted = os.path.join(output_dir, f"{base}.{target}")
    if not os.path.isfile(converted):
        raise RuntimeError(f"LibreOffice did not produce the expected {target.upper()}: {converted!r}")
    return converted


def office_to_pdf(cmd_prefix: list[str], source: str, output_dir: str, timeout: int = 120) -> str:
    """Convert an Office file (PPTX, DOCX, ODT, ...) to `<output_dir>/<name>.pdf` with LibreOffice headless."""
    return office_convert(cmd_prefix, source, output_dir, "pdf", timeout)


def render_office_to_pngs(
    cmd_prefix: list[str],
    pptx_path: str,
    output_dir: str,
    dpi: int,
    timeout: int = 120,
) -> list[str]:
    """Convert an Office file (PPTX or DOCX) → PDF via LibreOffice headless, then rasterize with pymupdf."""
    pdf_path = office_to_pdf(cmd_prefix, pptx_path, output_dir, timeout)
    try:
        return render_pdf_to_pngs(pdf_path, output_dir, dpi=dpi)
    finally:
        os.remove(pdf_path)


def render_pdf_to_pngs(pdf_path: str, output_dir: str, dpi: int = 150) -> list[str]:
    """Render every page of a PDF to `<output_dir>/slide_NNN.png`; returns the paths in page order."""
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    with pymupdf.open(pdf_path) as doc:
        for number in range(1, doc.page_count + 1):
            target = folder / f"slide_{number:03d}.png"
            doc[number - 1].get_pixmap(dpi=dpi).save(target)
            written.append(str(target))
    return written


def render_pptx_to_pngs(
    pptx_path: str,
    output_dir: str,
    dpi: int = 150,
) -> tuple[list[str], str]:
    """Render every slide of a PPTX to a numbered PNG sequence.

    Uses LibreOffice headless (PPTX -> PDF -> pymupdf). LibreOffice is
    required on every platform, with no fallback.

    Returns (png_files, converter).
    """
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    cmd = find_libreoffice()
    if cmd is None:
        raise RuntimeError(
            "LibreOffice is required to render PPTX slides (install via your "
            "package manager, e.g. libreoffice-impress, the macOS app bundle, or "
            "`flatpak install flathub org.libreoffice.LibreOffice`)."
        )
    png_files = render_office_to_pngs(cmd, pptx_path, output_dir, dpi)
    return png_files, "libreoffice"


def render_document_as_pngs(artifact_path: str, output_dir: str, dpi: int = 150) -> tuple[list[str], str]:
    """Render every page of a PDF or DOCX to a numbered PNG sequence. Returns (png_files, converter)."""
    if not os.path.isfile(artifact_path):
        raise FileNotFoundError(f"Artifact not found: {artifact_path!r}")
    suffix = os.path.splitext(artifact_path)[1].lower()
    if suffix == ".pdf":
        return render_pdf_to_pngs(artifact_path, output_dir, dpi=dpi), "pymupdf"
    if suffix not in (".docx", ".doc"):
        raise ValueError(f"Unsupported document artifact extension {suffix!r}; expected .pdf or .docx")
    command = find_libreoffice()
    if command is None:
        raise RuntimeError("LibreOffice is required to render DOCX documents to PNGs.")
    return render_office_to_pngs(command, artifact_path, output_dir, dpi=dpi), "libreoffice"
