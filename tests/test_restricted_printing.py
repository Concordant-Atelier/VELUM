"""Synthetic permission, raster burn-in and actual Qt print-to-PDF checks."""
import json
from math import floor,ceil
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf
from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPageLayout
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication, QDialog
from velum.app import VelumWindow, open_authenticated_pdf, render_text, render_choice_mark, source_fingerprint
from velum.richtext import normalized_html
from velum.printing import can_modify, print_dpi, render_flattened_page


PASSWORD = "synthetic-user"
SECRET = "SYNTHETIC_PRINT_SECRET"


class RestrictedPrintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.files = {}
        with pymupdf.open() as source:
            for rotation in (0, 90, 180, 270):
                page = source.new_page(width=300, height=400)
                page.insert_text((20, 40), SECRET)
                widget = pymupdf.Widget()
                widget.field_name = f"Name {rotation}"
                widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
                widget.rect = pymupdf.Rect(20, 90, 190, 112)
                widget.field_value = "Original"
                page.add_widget(widget)
                page.set_rotation(rotation)
            for name, permissions, password in (
                ("hq", pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ, PASSWORD),
                ("low", pymupdf.PDF_PERM_PRINT, PASSWORD),
                ("none", 0, PASSWORD),
                ("no_open_password", pymupdf.PDF_PERM_PRINT, ""),
            ):
                path = self.folder / (name + ".pdf")
                source.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                            owner_pw="synthetic-owner", user_pw=password, permissions=permissions)
                self.files[name] = path
        self.hashes = {name: source_fingerprint(p) for name, p in self.files.items()}
        self.window = VelumWindow(QSettings(str(self.folder / 'prefs.ini'), QSettings.Format.IniFormat))
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.confirm_unsaved = lambda: True
        self.window.close()
        self.app.processEvents()
        for name, path in self.files.items():
            self.assertEqual(source_fingerprint(path), self.hashes[name])

    def open(self, name="hq"):
        with patch('velum.app.QInputDialog.getText', return_value=(PASSWORD, True)), patch('velum.app.QMessageBox') as messages:
            self.window.load_pdf_path(self.files[name])
            messages.critical.assert_not_called()

    def edits(self):
        window = self.window
        window.form_values = {'Name 0': 'Pending value'}
        rect = pymupdf.Rect(20, 140, 180, 180)
        window.added_text = {0: [{'rect':rect, 'text':'Added\nText', 'font_family':'Arial',
                                 'font_size':12, 'html':normalized_html('Added\nText','Arial',12),
                                 'image':render_text('Added\nText', 'Arial', 12, rect, 0)}]}
        image = QImage(40, 20, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(0, 120, 0))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, 'PNG')
        picture = bytes(buffer.data())
        window.signatures = {0:[{'rect':pymupdf.Rect(20,220,100,260),'image':picture}]}
        choice_rect=pymupdf.Rect(200,220,220,240)
        window.choice_marks = {0:[{'rect':choice_rect,'style':'x','size':12,
                                  'image':render_choice_mark('x',12,choice_rect,0)}]}
        window.markups = {0:[{'rect':pymupdf.Rect(20,280,100,295),'style':'highlight'},
                             {'rect':pymupdf.Rect(20,310,100,325),'style':'strikeout'}]}
        for page in range(4):
            window.selections[page] = [pymupdf.Rect(10,20,290,55)]
        window.refresh_preview()

    def test_permission_quality_owner_and_passwordless_restriction(self):
        for name, expected in (("hq",600),("low",150),("no_open_password",150)):
            with open_authenticated_pdf(self.files[name], None if name=='no_open_password' else PASSWORD) as doc:
                self.assertFalse(can_modify(doc))
                self.assertEqual(print_dpi(doc,600),expected)
                state={'form_values':{},'added_text':{},'choice_marks':{},'signatures':{},'markups':{},'selections':{}}
                image=render_flattened_page(doc,0,state,600,for_print=True)
                self.assertEqual(image.width(),round(300*expected/72))
        with open_authenticated_pdf(self.files['none'],PASSWORD) as doc:
            with self.assertRaises(PermissionError): print_dpi(doc)
        with open_authenticated_pdf(self.files['none'],'synthetic-owner') as doc:
            self.assertTrue(can_modify(doc))
            self.assertEqual(print_dpi(doc),300)
        self.open('no_open_password')
        self.assertIsNone(self.window.source_password)
        with patch('velum.app.QFileDialog') as dialog, patch('velum.app.QMessageBox') as messages:
            self.assertFalse(self.window.save_pdf())
            dialog.assert_not_called()
            messages.warning.assert_called_once()

    def test_preview_edits_and_pixel_burn_in_all_rotations(self):
        self.open()
        self.edits()
        window=self.window
        self.assertIsNone(window.preview_document)
        self.assertTrue(window.dirty)
        for index in range(4):
            image=render_flattened_page(window.document,index,window.raster_state(),144)
            page=window.document[index]
            visible=pymupdf.Point(80,35)*page.rotation_matrix
            self.assertEqual(image.pixelColor(round(visible.x*2),round(visible.y*2)),QColor('black'))
            self.assertFalse(image.hasAlphaChannel())
            area=window.selections[index][0]*page.rotation_matrix
            pixels=bytes(image.constBits())
            for y in range(ceil(area.y0*2),floor(area.y1*2)):
                row=pixels[y*image.bytesPerLine()+ceil(area.x0*2)*3:y*image.bytesPerLine()+floor(area.x1*2)*3]
                self.assertTrue(row and not any(row))
            self.assertEqual(next(page.widgets()).field_value,'Original')
        window.toggle_output_preview(True)
        self.assertTrue(window.page_view.output_preview)
        self.assertEqual(window.page_view.pixmap.toImage().pixelColor(100,40),QColor('black'))
        window.exit_output_preview()
        window.step_history(-1)
        self.assertFalse(window.selections)
        window.step_history(1)
        self.assertTrue(window.selections)
        with self.assertRaises(PermissionError): window.processed_document()

    def test_real_qprinter_pdf_contains_only_final_raster_and_correct_page_sizes(self):
        self.open()
        self.edits()
        output=self.folder/'flattened.pdf'
        def dialog(printer,parent):
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(output))
            printer.setResolution(300)
            printer.setPageMargins(QMarginsF(0,0,0,0),QPageLayout.Unit.Point)
            from unittest.mock import Mock
            result=Mock()
            result.exec.return_value=QDialog.DialogCode.Accepted
            return result
        with patch('velum.app.QPrintDialog',side_effect=dialog),patch('velum.app.QMessageBox') as messages:
            self.window.print_pdf()
            messages.critical.assert_not_called()
        with pymupdf.open(output) as result:
            self.assertEqual(result.page_count,4)
            for index,page in enumerate(result):
                self.assertNotIn(SECRET,page.get_text())
                self.assertEqual(page.get_text().strip(),'')
                self.assertEqual(tuple(page.rect),tuple(self.window.document[index].rect))
                images=page.get_images()
                self.assertEqual(len(images),1)
                data=result.extract_image(images[0][0])['image']
                image=QImage.fromData(data)
                original=self.window.document[index]
                point=pymupdf.Point(80,35)*original.rotation_matrix
                color=image.pixelColor(round(point.x*image.width()/page.rect.width),
                                       round(point.y*image.height()/page.rect.height))
                self.assertLess(max(color.red(),color.green(),color.blue()),8)
        self.assertTrue(self.window.dirty)  # Printing is not a save.

    def test_restricted_session_reopen_and_mixed_tab_isolation(self):
        self.open()
        self.edits()
        session=self.folder/'work.velum'
        expected=self.window.edit_state()
        with patch('velum.app.QFileDialog') as dialog,patch('velum.app.QMessageBox'):
            dialog.return_value.exec.return_value=QDialog.DialogCode.Accepted
            dialog.return_value.selectedFiles.return_value=[str(session)]
            self.assertTrue(self.window.save_session())
        data=session.read_text()
        self.assertNotIn(PASSWORD,data)
        self.assertNotIn('synthetic-owner',data)
        self.assertEqual(json.loads(data)['version'],2)
        self.open('none')
        with patch('velum.app.QInputDialog.getText',return_value=(PASSWORD,True)) as password,patch('velum.app.QMessageBox') as messages:
            self.window.load_session_path(session)
            password.assert_called_once()
            messages.critical.assert_not_called()
        self.assertEqual(self.window.edit_state(),expected)
        self.assertFalse(self.window.dirty)
        self.assertEqual(len(self.window.history),1)
        self.assertEqual(self.window.print_button.text(),'Print Flattened Copy')
        self.window.activate_document(1)
        self.assertFalse(self.window.added_text)
        with patch('velum.app.QPrintDialog') as dialog,patch('velum.app.QMessageBox') as messages:
            self.window.print_pdf()
            dialog.assert_not_called()
            self.assertIn('does not permit printing',messages.critical.call_args.args[2])

    def test_source_overwrite_rejected_and_no_modified_pdf_preview(self):
        self.open('low')
        with patch('velum.app.create_processed_document',side_effect=AssertionError('Must use only raster preview')):
            self.edits()
            self.window.toggle_output_preview(True)
            self.window.exit_output_preview()
        def dialog(printer,parent):
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(str(self.files['low']))
            result=Mock()
            result.exec.return_value=QDialog.Accepted
            return result
        from unittest.mock import Mock
        with patch('velum.app.QPrintDialog',side_effect=dialog),patch('velum.app.QMessageBox') as messages:
            self.window.print_pdf()
            self.assertIn('source PDF cannot',messages.critical.call_args.args[2])


if __name__=='__main__':
    unittest.main()
