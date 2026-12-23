import os
from pathlib import Path
import subprocess
import sys


def document_folder():
    if override := os.getenv("AGATA_DOCUMENTS_DIR"):
        return Path(override).expanduser().resolve()
    home = Path.home()
    if sys.platform.startswith("linux"):
        try:
            folder = subprocess.check_output(
                ["xdg-user-dir", "DOCUMENTS"], text=True, timeout=3
            ).strip()
            if Path(folder).is_absolute():
                return Path(folder) / "Agata"
        except (OSError, subprocess.SubprocessError):
            pass
    return home / ("Documentos" if (home / "Documentos").is_dir() else "Documents") / "Agata"
