import sys
from pathlib import Path

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolBar,
    QWidget,
)


class VelumWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VELUM")
        self.resize(1000, 800)
        self.document = None
        self.zoom = 1.25

        toolbar = QToolBar("Document")
        self.addToolBar(toolbar)

        open_button = QPushButton("Open PDF")
        open_button.clicked.connect(self.open_pdf)
        toolbar.addWidget(open_button)
        toolbar.addSeparator()

        self.previous_button = QPushButton("Previous")
        self.previous_button.clicked.connect(self.previous_page)
        toolbar.addWidget(self.previous_button)

        self.page_number = QSpinBox()
        self.page_number.setPrefix("Page ")
        self.page_number.setMinimum(1)
        self.page_number.setEnabled(False)
        self.page_number.valueChanged.connect(self.show_page)
        toolbar.addWidget(self.page_number)

        self.page_total = QLabel("of 0")
        toolbar.addWidget(self.page_total)

        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(self.next_page)
        toolbar.addWidget(self.next_button)
        toolbar.addSeparator()

        zoom_out = QPushButton("−")
        zoom_out.setToolTip("Zoom out")
        zoom_out.clicked.connect(lambda: self.change_zoom(0.8))
        toolbar.addWidget(zoom_out)

        zoom_in = QPushButton("+")
        zoom_in.setToolTip("Zoom in")
        zoom_in.clicked.connect(lambda: self.change_zoom(1.25))
        toolbar.addWidget(zoom_in)

        self.page_view = QLabel("Open a PDF to view it")
        self.page_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_view.setBackgroundRole(QPalette.ColorRole.Base)
        self.page_view.setMinimumSize(1, 1)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(self.page_view)
        self.scroll_area.setWidgetResizable(False)
        self.setCentralWidget(self.scroll_area)

        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)

    def open_pdf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PDF", "", "PDF documents (*.pdf)"
        )
        if not path:
            return

        try:
            document = pymupdf.open(path)
            if document.page_count < 1:
                document.close()
                raise ValueError("The selected PDF has no pages.")
        except Exception as error:
            QMessageBox.critical(self, "Cannot open PDF", str(error))
            return

        if self.document is not None:
            self.document.close()
        self.document = document
        self.setWindowTitle(f"VELUM — {Path(path).name}")
        self.page_number.blockSignals(True)
        self.page_number.setRange(1, document.page_count)
        self.page_number.setValue(1)
        self.page_number.blockSignals(False)
        self.page_number.setEnabled(True)
        self.page_total.setText(f"of {document.page_count}")
        self.update_navigation()
        self.show_page(1)

    def show_page(self, page_number):
        if self.document is None:
            return
        page = self.document[page_number - 1]
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(self.zoom, self.zoom), alpha=False)
        pixels = bytes(pixmap.samples)
        image = QImage(
            pixels,
            pixmap.width,
            pixmap.height,
            pixmap.stride,
            QImage.Format.Format_RGB888,
        ).copy()
        self.page_view.setPixmap(QPixmap.fromImage(image))
        self.page_view.resize(pixmap.width, pixmap.height)
        self.update_navigation()

    def update_navigation(self):
        has_document = self.document is not None
        page = self.page_number.value()
        total = self.document.page_count if has_document else 0
        self.previous_button.setEnabled(has_document and page > 1)
        self.next_button.setEnabled(has_document and page < total)

    def previous_page(self):
        if self.document is not None:
            self.page_number.setValue(max(1, self.page_number.value() - 1))

    def next_page(self):
        if self.document is not None:
            self.page_number.setValue(
                min(self.document.page_count, self.page_number.value() + 1)
            )

    def change_zoom(self, factor):
        if self.document is None:
            return
        self.zoom = min(4.0, max(0.5, self.zoom * factor))
        self.show_page(self.page_number.value())

    def closeEvent(self, event):
        if self.document is not None:
            self.document.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("VELUM")
    window = VelumWindow()
    window.show()
    sys.exit(app.exec())
