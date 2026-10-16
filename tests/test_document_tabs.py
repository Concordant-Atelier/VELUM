"""Independent document tabs, close protection and output safety, using temp PDFs."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from velum.app import (
    VelumWindow, render_choice_mark, render_text, session_state_data, source_fingerprint,
)
from velum.richtext import normalized_html


class DocumentTabsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.a, self.b = self.folder / "alpha.pdf", self.folder / "beta.pdf"
        for path, count in ((self.a, 2), (self.b, 3)):
            with pymupdf.open() as document:
                for index in range(count):
                    page = document.new_page()
                    page.insert_text((50, 50), f"{path.stem} PAGE {index + 1} SYNTHETIC_SECRET")
                    if index == 0:
                        widget = pymupdf.Widget()
                        widget.field_name = "Name"
                        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
                        widget.rect = pymupdf.Rect(50, 85, 250, 115)
                        widget.field_value = "Original"
                        page.add_widget(widget)
                    if index == 1:
                        page.set_rotation(90)
                document.save(path)
        self.hashes = {path: source_fingerprint(path) for path in (self.a, self.b)}
        self.window = VelumWindow()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.confirm_unsaved = lambda: True
        self.window.close()
        self.app.processEvents()
        for path, digest in self.hashes.items():
            self.assertEqual(source_fingerprint(path), digest)

    def open_pair(self):
        self.window.load_pdf_path(self.a)
        a = self.window.context
        self.window.load_pdf_path(self.b)
        return a, self.window.context

    def save_dialog(self, path):
        dialog = patch("velum.app.QFileDialog")
        mocked = dialog.start()
        self.addCleanup(dialog.stop)
        mocked.return_value.exec.return_value = QDialog.DialogCode.Accepted
        mocked.return_value.selectedFiles.return_value = [str(path)]
        return mocked.return_value

    def full_edit(self):
        window = self.window
        window.form_values["Name"] = "Edited form"
        rect = pymupdf.Rect(50, 140, 260, 205)
        window.added_text[0] = [{
            "rect": rect, "text": "First line\nSecond line", "font_family": "Arial", "font_size": 12,
            "image": render_text("First line\nSecond line", "Arial", 12, rect, 0),
            "html": normalized_html("First line\nSecond line", "Arial", 12),
        }]
        rect = pymupdf.Rect(50, 220, 90, 260)
        window.choice_marks[0] = [{"rect": rect, "style": "check", "size": 12,
                                   "image": render_choice_mark("check", 12, rect, 0)}]
        window.signatures[0] = [{"rect": pymupdf.Rect(50, 280, 200, 330),
                                 "image": window.choice_marks[0][0]["image"]}]
        window.selections[0] = [pymupdf.Rect(40, 30, 400, 60)]
        window.refresh_preview()

    def test_empty_open_switch_page_zoom_sidebar_and_mouse_tab_switch(self):
        window = self.window
        self.assertEqual(window.tabs.count(), 0)
        self.assertFalse(window.close_tab_action.isEnabled())
        self.assertFalse(window.tool_buttons["text"].isEnabled())
        window.show()
        window.load_pdf_path(self.a)
        a = window.context
        window.add_selection(pymupdf.Rect(50, 200, 100, 230))
        window.page_number.setValue(2)
        window.zoom = 2.0
        window.show_page(2)
        self.app.processEvents()
        window.scroll_area.horizontalScrollBar().setValue(120)
        window.scroll_area.verticalScrollBar().setValue(80)
        window.load_pdf_path(self.b)
        b = window.context
        self.assertEqual(window.tabs.count(), 2)
        self.assertFalse(a.document.is_closed)
        self.assertEqual(window.page_number.value(), 1)
        self.assertEqual(window.zoom, 1.25)
        self.assertEqual(window.pages_list.count(), 3)
        self.assertEqual(window.edits_tree.topLevelItemCount(), 0)
        QTest.mouseClick(window.tabs, Qt.MouseButton.LeftButton, pos=window.tabs.tabRect(0).center())
        self.assertIs(window.context, a)
        self.assertEqual(window.page_number.value(), 2)
        self.assertEqual(window.zoom, 2.0)
        self.assertEqual(window.pages_list.count(), 2)
        self.assertEqual(window.edits_tree.topLevelItem(0).text(0), "Page 1")
        self.assertEqual(window.scroll_area.horizontalScrollBar().value(), 120)
        self.assertEqual(window.scroll_area.verticalScrollBar().value(), 80)
        window.page_number.setValue(1)
        window.set_tool("edit")
        window.page_view.set_selected_objects([{"type": "redact", "page": 0, "item": a.selections[0][0]}])
        window.tabs.setCurrentIndex(1)
        self.assertIs(window.context, b)
        self.assertFalse(window.page_view.selected_objects)
        self.assertIsNone(window.active_tool)
        window.cycle_tab(1)
        self.assertIs(window.context, a)
        window.cycle_tab(-1)
        self.assertIs(window.context, b)

    def test_independent_history_dirty_save_and_session_save(self):
        a, b = self.open_pair()
        window = self.window
        window.add_selection(pymupdf.Rect(100, 200, 150, 230))
        b_state = window.edit_state()
        b_baseline = b.saved_state
        window.tabs.setCurrentIndex(0)
        window.add_selection(pymupdf.Rect(40, 30, 400, 60))
        self.assertTrue(window.tabs.tabText(0).endswith(" *"))
        self.assertTrue(window.tabs.tabText(1).endswith(" *"))
        window.step_history(-1)
        self.assertFalse(a.dirty)
        self.assertTrue(b.dirty)
        self.assertFalse(window.tabs.tabText(0).endswith(" *"))
        window.step_history(1)
        self.assertTrue(a.dirty)
        output = self.folder / "alpha_edited.pdf"
        dialog = self.save_dialog(output)
        with patch("velum.app.QMessageBox.information"):
            self.assertTrue(window.save_pdf())
        self.assertFalse(a.dirty)
        self.assertTrue(b.dirty)
        self.assertEqual(b.saved_state, b_baseline)
        with pymupdf.open(output) as processed:
            self.assertNotIn("SYNTHETIC_SECRET", processed[0].get_text())
        session = self.folder / "alpha.velum"
        dialog.selectedFiles.return_value = [str(session)]
        with patch("velum.app.QMessageBox.information"):
            self.assertTrue(window.save_session())
        self.assertEqual(a.session_path, session)
        self.assertIsNone(b.session_path)
        window.tabs.setCurrentIndex(1)
        self.assertEqual(window.edit_state(), b_state)
        window.step_history(-1)
        self.assertFalse(b.dirty)
        self.assertFalse(a.dirty)
        window.step_history(1)
        self.assertEqual(window.edit_state(), b_state)

    def test_preview_is_closed_on_switch_and_never_leaks(self):
        a, b = self.open_pair()
        window = self.window
        window.tabs.setCurrentIndex(0)
        window.add_selection(pymupdf.Rect(40, 30, 400, 60))
        window.toggle_output_preview(True)
        output = a.output_document
        self.assertNotIn("SYNTHETIC_SECRET", output[0].get_text())
        window.tabs.setCurrentIndex(1)
        self.assertTrue(output.is_closed)
        self.assertIsNone(a.output_document)
        self.assertIsNone(b.output_document)
        self.assertFalse(window.page_view.output_preview)
        self.assertIn("beta", window.page_view.page.get_text())
        self.assertTrue(window.tool_buttons["text"].isEnabled())
        self.assertTrue(window.edits_dock.toggleViewAction().isEnabled())

    def test_session_new_tab_round_trip_all_objects(self):
        window = self.window
        window.load_pdf_path(self.a)
        self.full_edit()
        state = window.edit_state()
        self.assertEqual(len(window.edits_rows), 5)
        session = self.folder / "full.velum"
        self.save_dialog(session)
        with patch("velum.app.QMessageBox.information"):
            self.assertTrue(window.save_session())
        original = window.context
        window.load_pdf_path(self.b)
        b = window.context
        window.add_selection(pymupdf.Rect(300, 300, 350, 350))
        window.load_session_path(session)
        self.assertEqual(window.tabs.count(), 3)
        self.assertIsNot(window.context, original)
        self.assertEqual(window.edit_state(), state)
        self.assertTrue(b.dirty)
        self.assertFalse(window.dirty)
        self.assertEqual(len(window.history), 1)
        with window.processed_document() as processed:
            self.assertNotIn("SYNTHETIC_SECRET", processed[0].get_text())
            self.assertIn("Edited form", processed[0].get_text())
        self.assertEqual(session_state_data(state), json.loads(session.read_text())["state"])
        window.tabs.setCurrentIndex(1)
        self.assertEqual(len(window.edits_rows), 1)
        self.assertEqual(window.pages_list.count(), 3)
        window.render_next_thumbnail()
        window.tabs.setCurrentIndex(0)
        self.assertEqual(len(window.edits_rows), 5)
        self.assertEqual(window.pages_list.count(), 2)
        window.render_next_thumbnail()
        self.assertFalse(window.pages_list.item(0).icon().isNull())

    def test_invalid_opens_leave_tabs_and_active_work_intact(self):
        self.open_pair()
        window = self.window
        window.add_selection(pymupdf.Rect(100, 200, 150, 230))
        context, state = window.context, window.edit_state()
        invalid = self.folder / "invalid.pdf"
        invalid.write_text("not a PDF")
        malformed = self.folder / "invalid.velum"
        malformed.write_text("{broken")
        with patch("velum.app.QMessageBox.critical") as error:
            window.load_pdf_path(invalid)
            window.load_session_path(malformed)
            self.assertEqual(error.call_count, 2)
        self.assertEqual(window.tabs.count(), 2)
        self.assertIs(window.context, context)
        self.assertEqual(window.edit_state(), state)
        self.assertTrue(window.dirty)

    def test_close_clean_and_last_tab_leave_window_running(self):
        window = self.window
        window.show()
        a, b = self.open_pair()
        pdf_a, pdf_b = a.document, b.document
        self.assertTrue(window.close_tab(0))
        self.assertTrue(pdf_a.is_closed)
        self.assertIs(window.context, b)
        self.assertTrue(window.close_tab())
        self.assertTrue(pdf_b.is_closed)
        self.assertEqual(window.tabs.count(), 0)
        self.assertIsNone(window.document)
        self.assertTrue(window.isVisible())
        self.assertFalse(window.preview_button.isEnabled())
        self.assertFalse(window.undo_action.isEnabled())

    def test_dirty_close_cancel_discard_save_and_failed_save(self):
        window = self.window
        window.load_pdf_path(self.a)
        window.add_selection(pymupdf.Rect(50, 200, 100, 230))
        with patch("velum.app.QMessageBox.warning", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(window.close_tab())
        self.assertEqual(window.tabs.count(), 1)
        dialog = self.save_dialog(self.folder / "saved.pdf")
        with patch("velum.app.QMessageBox.warning", return_value=QMessageBox.StandardButton.Save):
            dialog.exec.return_value = QDialog.DialogCode.Rejected
            self.assertFalse(window.close_tab())
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            with patch.object(window, "processed_document", side_effect=OSError("synthetic failure")), \
                    patch("velum.app.QMessageBox.critical"):
                self.assertFalse(window.close_tab())
            self.assertEqual(window.tabs.count(), 1)
            with patch("velum.app.QMessageBox.information"):
                self.assertTrue(window.close_tab())
        window.load_pdf_path(self.b)
        window.add_selection(pymupdf.Rect(50, 200, 100, 230))
        with patch("velum.app.QMessageBox.warning", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(window.close_tab())

    def test_application_close_cancel_preserves_every_tab(self):
        a, b = self.open_pair()
        window = self.window
        window.add_selection(pymupdf.Rect(50, 200, 100, 230))
        window.tabs.setCurrentIndex(0)
        window.add_selection(pymupdf.Rect(150, 200, 200, 230))
        event = QCloseEvent()
        with patch("velum.app.QMessageBox.warning", side_effect=[QMessageBox.StandardButton.Discard,
                                                               QMessageBox.StandardButton.Cancel]):
            window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertEqual(window.tabs.count(), 2)
        self.assertFalse(a.document.is_closed)
        self.assertFalse(b.document.is_closed)
        self.assertTrue(a.dirty and b.dirty)
        self.assertIs(window.context, a)

    def test_encrypted_and_plain_tabs_password_isolation(self):
        encrypted = self.folder / "encrypted.pdf"
        with pymupdf.open(self.a) as document:
            document.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          owner_pw="synthetic owner", user_pw="synthetic password")
        window = self.window
        with patch("velum.app.QInputDialog.getText", return_value=("synthetic password", True)):
            window.load_pdf_path(encrypted)
        protected = window.context
        window.load_pdf_path(self.b)
        plain = window.context
        self.assertIsNone(plain.source_password)
        self.assertEqual(protected.source_password, "synthetic password")
        with patch("velum.app.QInputDialog.getText", side_effect=[("wrong", True), ("", False)]), \
                patch("velum.app.QMessageBox.warning"):
            window.load_pdf_path(encrypted)
        self.assertEqual(window.tabs.count(), 2)
        self.assertIs(window.context, plain)
        window.tabs.setCurrentIndex(0)
        window.add_selection(pymupdf.Rect(40, 30, 400, 60))
        with window.processed_document() as processed:
            self.assertNotIn("SYNTHETIC_SECRET", processed[0].get_text())
        session = self.folder / "encrypted.velum"
        self.save_dialog(session)
        with patch("velum.app.QMessageBox.information"):
            self.assertTrue(window.save_session())
        self.assertNotIn("synthetic password", session.read_text())
        self.assertTrue(window.close_tab())
        self.assertIsNone(protected.source_password)
        self.assertIs(window.context, plain)

    def test_multiple_startup_paths(self):
        self.window.load_startup_paths([str(self.a), str(self.b)])
        self.assertEqual(self.window.tabs.count(), 2)
        self.assertEqual([context.source_path for context in self.window.documents], [self.a, self.b])

    def test_save_cannot_overwrite_another_tabs_source(self):
        self.open_pair()
        self.assertTrue(self.window.is_source_path(self.a))
        self.assertTrue(self.window.is_source_path(self.b))
        self.save_dialog(self.a)
        with patch("velum.app.QMessageBox.critical") as error:
            self.assertFalse(self.window.save_pdf())
            self.assertIn("cannot be overwritten", error.call_args.args[2])

    def test_mixed_movement_resize_clipboard_delete_stay_in_active_context(self):
        a, b = self.open_pair()
        window = self.window
        window.tabs.setCurrentIndex(0)
        self.full_edit()
        window.set_tool("edit")
        refs = [{"type": kind, "page": 0, "item": collection[0][0]} for kind, collection in (
            ("text", window.added_text), ("signature", window.signatures),
            ("mark", window.choice_marks), ("redact", window.selections),
        )]
        window.page_view.set_selected_objects(refs)
        window.nudge_selected(1, 5)
        self.assertEqual(tuple(window.added_text[0][0]["rect"]), (51, 145, 261, 210))
        self.assertEqual(tuple(window.selections[0][0]), (41, 35, 401, 65))
        self.assertFalse(b.dirty)
        self.assertEqual(len(window.edits_tree.selectedItems()), 4)
        window.clipboard_operation("copy")
        window.clipboard_operation("duplicate")
        self.assertEqual(len(window.added_text[0]), 2)
        window.delete_selected()
        self.assertEqual(len(window.added_text[0]), 1)
        window.step_history(-1)
        self.assertEqual(len(window.added_text[0]), 2)
        window.step_history(1)
        entry = window.signatures[0][0]
        window.page_view.set_selected_objects([{"type": "signature", "page": 0, "item": entry}])
        window.resize_signature(entry, pymupdf.Rect(51, 285, 231, 345))
        self.assertEqual(tuple(entry["rect"]), (51, 285, 231, 345))
        ref = {"type": "redact", "page": 0, "item": window.selections[0][0]}
        window.page_view.set_selected_objects([ref])
        window.resize_object(ref, pymupdf.Rect(41, 35, 410, 70))
        self.assertEqual(tuple(window.selections[0][0]), (41, 35, 410, 70))
        window.tabs.setCurrentIndex(1)
        self.assertFalse(window.object_clipboard)
        self.assertFalse(window.signatures or window.selections or window.added_text)
        window.tabs.setCurrentIndex(0)
        window.page_number.setValue(2)
        window.clipboard_operation("paste")
        self.assertEqual(len(a.added_text[1]), 1)
        self.assertFalse(b.added_text)


if __name__ == "__main__":
    unittest.main()
