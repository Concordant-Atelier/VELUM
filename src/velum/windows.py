"""Small Windows identity/resource helpers shared by source and standalone launches."""
import ctypes
import sys
from pathlib import Path

from PySide6.QtGui import QIcon


def configure_application(app):
    app.setApplicationName("VELUM")
    app.setOrganizationName("Concordant Atelier")
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ConcordantAtelier.VELUM")
    module = Path(__file__).resolve()
    for icon in (module.parent / "assets" / "velum.ico", module.parents[2] / "assets" / "velum.ico"):
        if icon.is_file():
            app.setWindowIcon(QIcon(str(icon)))
            break
