"""Synthetic encrypted-PDF checks; no personal documents or passwords are stored."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from velum.app import (
    PdfPasswordRejected, PdfPasswordRequired, VelumWindow, create_processed_document,
    open_authenticated_pdf, source_fingerprint,
)


PASSWORD = "synthetic-open-password"
SECRET = "SYNTHETIC_REDACTION_SECRET"


class PasswordPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.plain = self.folder / "plain.pdf"
        self.encrypted = self.folder / "protected.pdf"
        self.session = self.folder / "work.velum"
        self.output = self.folder / "edited.pdf"
        source = pymupdf.open()
        page = source.new_page()
        page.insert_text((50, 50), SECRET)
        widget = pymupdf.Widget()
        widget.field_name = "Synthetic Name"
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pymupdf.Rect(50, 90, 230, 120)
        widget.field_value = "Original"
        page.add_widget(widget)
        source.save(self.plain)
        source.save(
            self.encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="synthetic-owner-password", user_pw=PASSWORD,
        )
        source.close()
        self.original_hash = source_fingerprint(self.encrypted)
        self.window = VelumWindow()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.confirm_unsaved = lambda: True
        self.window.close()
        self.app.processEvents()

    def open_protected(self, responses=((PASSWORD, True),)):
        with patch("velum.app.QInputDialog") as dialog, patch("velum.app.QMessageBox") as messages:
            dialog.getText.side_effect = responses
            self.window.load_pdf_path(self.encrypted, confirm=False)
            return dialog, messages

    def test_unencrypted_open_and_password_api(self):
        with patch("velum.app.QInputDialog") as dialog:
            self.window.load_pdf_path(self.plain)
            dialog.getText.assert_not_called()
        self.assertEqual(self.window.source_path, self.plain)
        self.assertIsNone(self.window.source_password)
        with self.assertRaises(PdfPasswordRequired):
            open_authenticated_pdf(self.encrypted)
        with self.assertRaises(PdfPasswordRejected):
            open_authenticated_pdf(self.encrypted, "wrong")
        with open_authenticated_pdf(self.encrypted, PASSWORD) as document:
            self.assertIn(SECRET, document[0].get_text())

    def test_wrong_then_correct_and_cancel_keep_existing_work(self):
        self.window.load_pdf_path(self.plain)
        self.window.selections[0] = [pymupdf.Rect(40, 30, 260, 60)]
        self.window.update_dirty()
        previous = (self.window.document, self.window.source_path, self.window.edit_state(),
                    self.window.dirty, self.window.history_index)
        dialog, messages = self.open_protected((("wrong", True), ("", False)))
        self.assertEqual(dialog.getText.call_count, 2)
        self.assertIn(self.encrypted.name, dialog.getText.call_args.args[2])
        self.assertEqual(dialog.getText.call_args.args[3], QLineEdit.EchoMode.Password)
        self.assertEqual(messages.warning.call_count, 1)
        self.assertIs(self.window.document, previous[0])
        self.assertEqual((self.window.source_path, self.window.edit_state(), self.window.dirty,
                          self.window.history_index), previous[1:])
        dialog, messages = self.open_protected((("wrong", True), (PASSWORD, True)))
        self.assertEqual(dialog.getText.call_count, 2)
        self.assertEqual(messages.warning.call_count, 1)
        self.assertEqual(self.window.source_password, PASSWORD)
        self.assertEqual(self.window.source_path, self.encrypted)
        self.assertFalse(self.window.dirty)
        self.assertEqual((self.window.history_index, len(self.window.history)), (0, 1))
        self.window.load_pdf_path(self.plain, confirm=False)
        self.assertIsNone(self.window.source_password)

    def test_processed_preview_save_print_and_source_integrity(self):
        self.open_protected()
        # The full secret is inside the known redaction region.
        self.window.selections[0] = [pymupdf.Rect(40, 30, 300, 60)]
        self.window.form_values["Synthetic Name"] = "Edited"
        self.window.update_dirty()
        self.window.refresh_preview()
        self.assertIsNotNone(self.window.preview_document)
        self.window.toggle_output_preview(True)
        self.assertIsNotNone(self.window.output_document)
        self.assertNotIn(SECRET, self.window.output_document[0].get_text())
        self.window.exit_output_preview()
        with self.window.processed_document() as processed:
            self.assertNotIn(SECRET, processed[0].get_text())
            self.assertIn("Edited", processed[0].get_text())
            self.assertGreater(processed[0].get_pixmap().width, 0)
        with patch("velum.app.QPrintDialog") as print_dialog, patch("velum.app.QMessageBox") as messages:
            print_dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            self.window.print_pdf()
            print_dialog.assert_called_once()
            messages.critical.assert_not_called()
        with patch("velum.app.QFileDialog") as file_dialog, patch("velum.app.QMessageBox") as messages:
            file_dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            file_dialog.return_value.selectedFiles.return_value = [str(self.output)]
            self.assertTrue(self.window.save_pdf())
            messages.critical.assert_not_called()
        with open_authenticated_pdf(self.output, PASSWORD) as saved:
            self.assertNotIn(SECRET, saved[0].get_text())
            self.assertIn("Edited", saved[0].get_text())
        with pymupdf.open(self.output) as saved:
            self.assertTrue(saved.needs_pass)  # Saving must not silently remove encryption.
        self.assertEqual(source_fingerprint(self.encrypted), self.original_hash)
        self.assertFalse(self.window.dirty)

    def test_encrypted_session_round_trip_requires_password_again(self):
        self.open_protected()
        self.window.selections[0] = [pymupdf.Rect(40, 30, 300, 60)]
        self.window.form_values["Synthetic Name"] = "Session Edit"
        self.window.update_dirty()
        expected_state = self.window.edit_state()
        with patch("velum.app.QFileDialog") as file_dialog, patch("velum.app.QMessageBox") as messages:
            file_dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            file_dialog.return_value.selectedFiles.return_value = [str(self.session)]
            self.assertTrue(self.window.save_session())
            messages.critical.assert_not_called()
        saved_json = self.session.read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, saved_json)
        self.assertNotIn("synthetic-owner-password", saved_json)
        self.assertEqual(json.loads(saved_json)["source"]["sha256"], self.original_hash)
        self.window.load_pdf_path(self.plain, confirm=False)
        self.window.selections[0] = [pymupdf.Rect(300, 300, 340, 340)]
        self.window.update_dirty()
        prior = (self.window.document, self.window.source_path, self.window.edit_state(),
                 self.window.dirty, self.window.history_index)
        mismatched = self.folder / "mismatched.velum"
        wrong_source = json.loads(saved_json)
        wrong_source["source"]["sha256"] = "0" * 64
        mismatched.write_text(json.dumps(wrong_source), encoding="utf-8")
        with patch("velum.app.QInputDialog") as dialog, patch("velum.app.QMessageBox") as messages:
            self.window.load_session_path(mismatched, confirm=False)
            dialog.getText.assert_not_called()
            self.assertIn("SHA-256", messages.critical.call_args.args[2])
        with patch("velum.app.QInputDialog") as dialog, patch("velum.app.QMessageBox") as messages:
            dialog.getText.side_effect = [("wrong", True), ("", False)]
            self.window.load_session_path(self.session, confirm=False)
            self.assertEqual(dialog.getText.call_count, 2)
            self.assertEqual(messages.warning.call_count, 1)
        self.assertIs(self.window.document, prior[0])
        self.assertEqual((self.window.source_path, self.window.edit_state(), self.window.dirty,
                          self.window.history_index), prior[1:])
        with patch("velum.app.QInputDialog") as dialog, patch("velum.app.QMessageBox") as messages:
            dialog.getText.return_value = (PASSWORD, True)
            self.window.load_session_path(self.session, confirm=False)
            dialog.getText.assert_called_once()
            messages.critical.assert_not_called()
        self.assertEqual(self.window.source_path, self.encrypted)
        self.assertEqual(self.window.source_password, PASSWORD)
        self.assertEqual(self.window.edit_state(), expected_state)
        self.assertEqual((self.window.history_index, len(self.window.history)), (0, 1))
        self.assertFalse(self.window.dirty)
        with self.window.processed_document() as processed:
            self.assertNotIn(SECRET, processed[0].get_text())
        self.window.selections[0].append(pymupdf.Rect(350, 350, 360, 360))
        self.window.update_dirty()
        self.assertTrue(self.window.dirty)
        self.window.step_history(-1)
        self.assertEqual(self.window.edit_state(), expected_state)
        self.assertFalse(self.window.dirty)
        self.window.step_history(1)
        self.assertTrue(self.window.dirty)
        self.assertEqual(source_fingerprint(self.encrypted), self.original_hash)

    def test_restricted_user_password_does_not_bypass_pdf_permissions(self):
        restricted = self.folder / "restricted.pdf"
        with pymupdf.open(self.plain) as source:
            source.save(
                restricted, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw="synthetic-owner-password", user_pw=PASSWORD, permissions=0,
            )
        with self.assertRaises(PermissionError):
            create_processed_document(restricted, {}, {}, {}, {}, {}, password=PASSWORD)
        with patch("velum.app.QInputDialog") as dialog, patch("velum.app.QMessageBox"):
            dialog.getText.return_value = (PASSWORD, True)
            self.window.load_pdf_path(restricted, confirm=False)
        self.assertEqual(self.window.source_path, restricted)
        with patch("velum.app.QMessageBox") as messages:
            self.window.print_pdf()
            messages.critical.assert_called_once()
            self.assertIn("does not permit printing", messages.critical.call_args.args[2])
        with create_processed_document(restricted, {}, {}, {}, {}, {},
                                       password="synthetic-owner-password") as processed:
            self.assertEqual(processed.page_count, 1)


if __name__ == "__main__":
    unittest.main()
