"""Synthetic Windows driver negotiation failures and real raster PDF output."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf
from PySide6.QtCore import QMarginsF, QRectF, QSettings
from PySide6.QtGui import QImage, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication, QDialog
from velum.app import VelumWindow, source_fingerprint
from velum.printing import fitted_print_rect, print_dpi, render_flattened_page, source_page_size


class ReportingDriver:
    """Driver with rounded media reports and independently accepted orientation."""
    def __init__(self, reject=False, false_result=False):
        self.layout = QPageLayout(QPageSize(QPageSize.Letter), QPageLayout.Portrait, QMarginsF())
        self.reject = reject
        self.false_result = false_result
        self.requests = []
        # Deliberately not equal to the source dimensions; never used as a gate.
        self.supportedPageSizes = Mock(return_value=[QPageSize(QPageSize.A4)])

    def pageLayout(self):
        return QPageLayout(self.layout)

    def setPageLayout(self, layout):
        self.requests.append(QPageLayout(layout))
        if not self.reject:
            self.layout = QPageLayout(layout)
        return not (self.reject or self.false_result)

    def setPageSize(self, size):
        if not self.reject:
            self.layout.setPageSize(size)
        return not self.reject

    def setPageOrientation(self, orientation):
        self.layout.setOrientation(orientation)
        return True


class PrintingFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_standard_media_rounding_false_driver_result_and_custom_fallback(self):
        with pymupdf.open() as document:
            for width, height, standard in ((612.04, 791.96, QPageSize.Letter),
                                             (791.96, 612.04, QPageSize.Letter),
                                             (595.2756, 841.8898, QPageSize.A4)):
                with self.subTest(size=(width, height)):
                    page = document.new_page(width=width, height=height)
                    for false_result in (False, True):
                        driver = ReportingDriver(false_result=false_result)
                        self.assertTrue(source_page_size(driver, page))
                        self.assertEqual(driver.requests[0].pageSize().id(), standard)
                        self.assertEqual(driver.layout.orientation(),
                                         QPageLayout.Landscape if width > height else QPageLayout.Portrait)
                        driver.supportedPageSizes.assert_not_called()
            custom = document.new_page(width=450, height=630)
            driver = ReportingDriver(reject=True)
            self.assertFalse(source_page_size(driver, custom))
            self.assertEqual(driver.layout.pageSize().id(), QPageSize.Letter)

    def test_fit_uses_actual_printable_area_without_stretch_or_crop(self):
        for width, height in ((612, 792), (792, 612), (595, 842), (450, 630)):
            image = QImage(width, height, QImage.Format_RGB888)
            # Offset is already accounted for by QPrinter fullPage=False.
            area = QRectF(36, 36, 540, 720)
            rect = fitted_print_rect(image, area)
            self.assertTrue(QRectF(0, 0, area.width(), area.height()).contains(rect))
            self.assertAlmostEqual(rect.width()/rect.height(), width/height)
            self.assertAlmostEqual(rect.center().x(), area.width()/2)
            self.assertAlmostEqual(rect.center().y(), area.height()/2)
        with self.assertRaises(RuntimeError):
            fitted_print_rect(image, QRectF())

    def test_rejected_sizes_print_letter_landscape_a4_custom_with_burned_redactions(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / 'synthetic-restricted.pdf'
            output = folder / 'flattened.pdf'
            colors = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1))
            with pymupdf.open() as document:
                for width, height, rotation in ((612, 792, 0), (612, 792, 90),
                                                 (595.2756, 841.8898, 0), (450, 630, 0)):
                    page = document.new_page(width=width, height=height)
                    page.insert_text((20, 40), 'FALLBACK_REDACTION_SECRET')
                    for (x, y), color in zip(((2, 2), (width-8, 2), (2, height-8), (width-8, height-8)), colors):
                        page.draw_rect(pymupdf.Rect(x, y, x+6, y+6), color=None, fill=color)
                    page.set_rotation(rotation)
                document.save(source, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                              owner_pw='synthetic-owner', user_pw='synthetic-user',
                              permissions=pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ)
            before = source_fingerprint(source)
            window = VelumWindow(QSettings(str(folder/'prefs.ini'), QSettings.IniFormat))
            try:
                with patch('velum.app.QInputDialog.getText', return_value=('synthetic-user', True)), patch('velum.app.QMessageBox'):
                    window.load_pdf_path(source)
                for index in range(4):
                    window.selections[index] = [pymupdf.Rect(10, 20, 290, 55)]
                real_size = QPrinter.setPageSize
                def dialog(printer, parent):
                    printer.setOutputFormat(QPrinter.PdfFormat)
                    printer.setOutputFileName(str(output))
                    printer.setResolution(300)
                    real_size(printer, QPageSize(QPageSize.Letter))
                    printer.setPageMargins(QMarginsF(36, 36, 36, 36), QPageLayout.Point)
                    return Mock(exec=Mock(return_value=QDialog.Accepted))
                with patch('velum.app.QPrintDialog', side_effect=dialog), \
                     patch.object(QPrinter, 'setPageLayout', return_value=False), \
                     patch.object(QPrinter, 'setPageSize', return_value=False), \
                     patch('velum.app.create_processed_document', side_effect=AssertionError('No modified source PDF')), \
                     patch('velum.app.render_flattened_page', wraps=render_flattened_page) as compositor, \
                     patch('velum.app.QMessageBox') as messages:
                    window.print_pdf()
                    messages.critical.assert_not_called()
                    messages.question.assert_not_called()  # Margins fit automatically.
                    self.assertEqual(compositor.call_count, 4)
                    self.assertTrue(all(call.kwargs['for_print'] for call in compositor.call_args_list))
                with pymupdf.open(output) as printed:
                    self.assertEqual(printed.page_count, 4)
                    for index, page in enumerate(printed):
                        with self.subTest(page=index):
                            original = window.document[index]
                            self.assertEqual(page.get_text().strip(), '')
                            images = page.get_images()
                            self.assertEqual(len(images), 1)
                            placed = page.get_image_rects(images[0][0])[0]
                            self.assertTrue(pymupdf.Rect(35.5, 35.5, page.rect.width-35.5, page.rect.height-35.5).contains(placed))
                            self.assertAlmostEqual(placed.width/placed.height,
                                                   original.rect.width/original.rect.height, delta=.002)
                            image = QImage.fromData(printed.extract_image(images[0][0])['image'])
                            factor = image.width()/original.rect.width
                            point = pymupdf.Point(80, 35)*original.rotation_matrix
                            pixel = image.pixelColor(round(point.x*factor), round(point.y*factor))
                            self.assertLess(max(pixel.red(), pixel.green(), pixel.blue()), 8)
                            bounds = original.rect*original.derotation_matrix
                            for (x, y), expected in zip(((5, 5), (bounds.width-5, 5),
                                                         (5, bounds.height-5), (bounds.width-5, bounds.height-5)), colors):
                                point = pymupdf.Point(x, y)*original.rotation_matrix
                                pixel = image.pixelColor(round(point.x*factor), round(point.y*factor))
                                self.assertLess(max(abs(actual-255*want) for actual, want in
                                                    zip((pixel.red(), pixel.green(), pixel.blue()), expected)), 30)
                self.assertEqual(before, source_fingerprint(source))
                with patch('velum.app.print_dpi', side_effect=PermissionError('This PDF does not permit printing.')), \
                     patch('velum.app.QPrintDialog') as dialog_mock, patch('velum.app.QMessageBox') as messages:
                    window.print_pdf()
                    dialog_mock.assert_not_called()
                    messages.critical.assert_called_once()
            finally:
                window.confirm_unsaved = lambda: True
                window.close()
                self.app.processEvents()

    def test_high_quality_resolution_and_prohibited_permissions(self):
        allowed = Mock(permissions=pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ)
        self.assertEqual(print_dpi(allowed, 72), 300)
        self.assertEqual(print_dpi(allowed, 1200), 600)
        self.assertEqual(print_dpi(Mock(permissions=pymupdf.PDF_PERM_PRINT), 600), 150)
        with self.assertRaises(PermissionError):
            print_dpi(Mock(permissions=0), 600)
