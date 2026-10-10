import platform
import sys

import pymupdf
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget


def main():
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text(
        (72, 100),
        "VELUM ARM64 PDF Rendering Test",
        fontsize=20,
        fontname="helv",
    )

    # Reopen the generated PDF from memory so rendering uses its serialized page content.
    rendered_document = pymupdf.open(stream=document.tobytes(), filetype="pdf")
    rendered_page = rendered_document[0]
    pixmap = rendered_page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)

    # Own the pixel bytes and detach the QImage from the temporary buffer.
    pixels = bytes(pixmap.samples)
    image = QImage(
        pixels,
        pixmap.width,
        pixmap.height,
        pixmap.stride,
        QImage.Format.Format_RGB888,
    ).copy()

    app = QApplication(sys.argv)
    window = QWidget()
    window.setWindowTitle("VELUM — ARM64 Compatibility Test")

    details = QLabel(
        f"Python: {platform.python_version()}\n"
        f"Machine architecture: {platform.machine()}\n"
        f"PySide6: {__import__('PySide6').__version__}\n"
        f"PyMuPDF: {pymupdf.VersionBind}"
    )
    preview = QLabel()
    preview.setPixmap(QPixmap.fromImage(image))

    layout = QVBoxLayout(window)
    layout.addWidget(details)
    layout.addWidget(preview)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
