"""Synthetic rich-text, markup, measurements and precision editing acceptance."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QFont, QImage, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from velum.app import (
    AddTextDialog, TextFitError, VelumWindow, load_session_state, render_text,
    session_state_data, source_fingerprint,
)
from velum.precision import points, units, snap_axis, tick_steps, vector_targets
from velum.richtext import normalized_html, text_document


class PrecisionEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.pdf = self.folder / "form.pdf"
        with pymupdf.open() as doc:
            for rotation in (0, 90, 180, 270):
                page = doc.new_page(width=400, height=500)
                page.insert_text((20, 30), "KNOWN_REDACTION_SECRET")
                page.draw_line((50, 100), (350, 100))
                page.draw_line((50, 100), (50, 400))
                page.draw_rect(pymupdf.Rect(100, 150, 200, 190))
                page.set_rotation(rotation)
            doc.save(self.pdf)
        self.before = source_fingerprint(self.pdf)
        settings = QSettings(str(self.folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window = VelumWindow(settings=settings)
        self.addCleanup(self.dispose)
        self.window.load_pdf_path(self.pdf)

    def dispose(self):
        self.window.confirm_unsaved = lambda: True
        self.window.close()
        self.app.processEvents()
        self.assertEqual(self.before, source_fingerprint(self.pdf))

    def add_text(self, text="A line\nSecond line", rich_html=None):
        rect = pymupdf.Rect(80, 230, 300, 330)
        entry = {"text": text, "font_family": "Arial", "font_size": 12, "rect": rect,
                 "html": normalized_html(text, "Arial", 12, rich_html)}
        entry["image"] = render_text(text, "Arial", 12, rect, 0, entry["html"])
        self.window.added_text.setdefault(0, []).append(entry)
        self.window.refresh_preview()
        self.window.set_tool("edit")
        ref = {"type": "text", "page": 0, "item": entry}
        self.window.page_view.set_selected_objects([ref])
        return ref

    def test_rich_mixed_styles_lists_alignment_and_black_rendering(self):
        dialog = AddTextDialog("Arial", 12, pymupdf.Rect(20, 50, 380, 480), 0,
                               pymupdf.Rect(0, 0, 400, 500), text="Bold italic underline\nOne\nTwo")
        self.addCleanup(dialog.close)
        editor = dialog.text_editor
        cursor = editor.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        dialog.formatting.styles[0].trigger()
        cursor.setPosition(5)
        cursor.setPosition(11, QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        dialog.formatting.styles[1].trigger()
        dialog.formatting.set_size(16)
        dialog.formatting.set_family(QFont("Times New Roman"))
        cursor.setPosition(12)
        cursor.setPosition(21, QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        dialog.formatting.styles[2].trigger()
        cursor.setPosition(22)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        dialog.formatting.list_style(QTextListFormat.Style.ListDecimal)
        dialog.formatting.indent(1)
        editor.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        with patch("velum.app.QMessageBox") as messages:
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, str(messages.mock_calls))
        restored = text_document(editor.toPlainText(), "Arial", 12, dialog.rich_html)
        self.assertEqual(restored.toPlainText(), editor.toPlainText())
        fragments = []
        block = restored.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragments.append(iterator.fragment().charFormat())
                iterator += 1
            block = block.next()
        self.assertTrue(any(fmt.fontWeight() >= QFont.Weight.Bold for fmt in fragments))
        self.assertTrue(any(fmt.fontItalic() for fmt in fragments))
        self.assertTrue(any(fmt.fontUnderline() for fmt in fragments))
        self.assertTrue(any(fmt.fontPointSize() == 16 for fmt in fragments))
        block = restored.findBlock(22)
        self.assertEqual(block.textList().format().style(), QTextListFormat.Style.ListDecimal)
        self.assertGreaterEqual(block.textList().format().indent(), 2)
        self.assertTrue(block.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
        image = QImage.fromData(dialog.rendered_image)
        dark = False
        for y in range(0, image.height(), 3):
            for x in range(0, image.width(), 3):
                color = image.pixelColor(x, y)
                if color.alpha() > 200:
                    self.assertEqual((color.red(), color.green(), color.blue()), (0, 0, 0))
                    dark = True
        self.assertTrue(dark)

    def test_bullets_outdent_and_external_paste_is_plain(self):
        from PySide6.QtCore import QMimeData
        dialog = AddTextDialog("Arial", 12, pymupdf.Rect(20, 50, 380, 480), 0,
                               pymupdf.Rect(0, 0, 400, 500), text="One\nTwo")
        self.addCleanup(dialog.close)
        cursor = dialog.text_editor.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        dialog.text_editor.setTextCursor(cursor)
        dialog.formatting.list_style(QTextListFormat.Style.ListDisc)
        dialog.formatting.indent(1)
        dialog.formatting.indent(-1)
        self.assertEqual(cursor.currentList().format().indent(), 1)
        self.assertEqual(cursor.currentList().format().style(), QTextListFormat.Style.ListDisc)
        mime = QMimeData()
        mime.setText("Safe text")
        mime.setHtml('<img src="file:///private.png"><script>bad()</script>')
        dialog.text_editor.insertFromMimeData(mime)
        self.assertIn("Safe text", dialog.text_editor.toPlainText())
        self.assertNotIn("img", dialog.text_editor.toHtml())
        cursor = dialog.text_editor.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        dialog.text_editor.setTextCursor(cursor)
        dialog.formatting.styles[0].setChecked(False)
        dialog.formatting.styles[0].trigger()
        internal = dialog.text_editor.createMimeDataFromSelection()
        dialog.text_editor.insertFromMimeData(internal)
        self.assertIn("font-weight:700", dialog.text_editor.toHtml())

    def test_unsafe_session_html_rejected(self):
        for content in ('<img src="https://example.invalid/image">', '<a href="file:///x">x</a>',
                        '<script>x</script>', '<table><tr><td>x</td></tr></table>',
                        '<p style="font-family:url(file:///x)">x</p>'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                normalized_html("x", "Arial", 12, content)

    def test_rich_fit_expand_resize_copy_and_history(self):
        html = '<p><b>Bold text</b><br/><i>Second line</i></p>'
        # Qt's explicit break is represented by a newline in the fallback.
        text = "Bold text\nSecond line"
        ref = self.add_text(text, html)
        self.window.resize_object(ref, pymupdf.Rect(80, 230, 200, 310))
        self.assertEqual(ref["item"]["rect"].width, 120)
        old_rect = tuple(ref["item"]["rect"])
        with patch("velum.app.QMessageBox.information"):
            self.window.resize_object(ref, pymupdf.Rect(80, 230, 85, 235))
        self.assertEqual(tuple(ref["item"]["rect"]), old_rect)
        dialog = AddTextDialog("Arial", 12, pymupdf.Rect(20, 50, 140, 55), 0,
                               pymupdf.Rect(0, 0, 400, 500), text=text, rich_html=ref["item"]["html"])
        self.addCleanup(dialog.close)
        try:
            render_text(text, "Arial", 12, dialog.pdf_rect, 0, dialog.rich_html)
        except TextFitError as error:
            rect, image = dialog.expand_text_box(text, "Arial", 12, error)
        else:
            self.fail("The intentionally short box should not fit.")
        self.assertEqual(rect.x0, 20)
        self.assertEqual(rect.y0, 50)
        self.assertEqual(rect.width, 120)
        self.assertGreater(rect.height, 5)
        self.assertTrue(image)
        self.window.clipboard_operation("copy")
        self.window.page_number.setValue(2)
        self.window.clipboard_operation("paste")
        self.assertEqual(self.window.added_text[1][0]["html"], ref["item"]["html"])
        self.window.step_history(-1)
        self.assertFalse(self.window.added_text.get(1))
        self.window.step_history(1)
        self.assertEqual(len(self.window.added_text[1]), 1)

    def test_markup_output_history_sidebar_and_redaction_last(self):
        window = self.window
        window.place_region("highlight", pymupdf.Rect(210, 210, 280, 240))
        window.place_region("strikeout", pymupdf.Rect(210, 260, 280, 280))
        self.assertEqual(len(window.markups[0]), 2)
        labels = [row.text(0) for row, ref in window.edits_rows.values()]
        self.assertEqual(labels, ["Highlight", "Strikeout"])
        refs = [{"type": "markup", "page": 0, "item": item} for item in window.markups[0]]
        window.set_tool("edit")
        window.page_view.set_selected_objects(refs)
        window.nudge_selected(1, 5)
        window.page_view.set_selected_objects([refs[0]])
        window.resize_object(refs[0], pymupdf.Rect(211, 215, 290, 250))
        window.clipboard_operation("duplicate")
        window.delete_selected()
        self.assertEqual(len(window.markups[0]), 2)
        window.step_history(-1)
        self.assertEqual(len(window.markups[0]), 3)
        window.step_history(1)
        with window.processed_document() as doc:
            drawings = doc[0].get_drawings()
            self.assertTrue(any(d.get("fill") == (1, 1, 0) and abs(d.get("fill_opacity", 0)-0.3) < 0.001 for d in drawings))
            self.assertTrue(any(abs((d.get("width") or 0)-0.8) < 0.001 for d in drawings))
        window.selections[0] = [pymupdf.Rect(10, 10, 300, 40), pymupdf.Rect(200, 200, 300, 300)]
        window.refresh_edits()
        with window.processed_document() as doc:
            self.assertNotIn("KNOWN_REDACTION_SECRET", doc[0].get_text())
            pixmap = doc[0].get_pixmap()
            self.assertEqual(pixmap.pixel(240, 230), (0, 0, 0))

    def test_session_v1_migration_and_v2_round_trip(self):
        ref = self.add_text()
        old = session_state_data(self.window.edit_state())
        old.pop("markups")
        old["added_text"]["0"][0].pop("html")
        migrated = load_session_state(old, self.window.document, 1)
        migrated_data = session_state_data(migrated)
        self.assertIn("html", migrated_data["added_text"]["0"][0])
        self.assertEqual(migrated_data["markups"], {})
        legacy = self.folder / "legacy.velum"
        legacy.write_text(json.dumps({"format": "VELUM", "version": 1, "source": {
            "path": str(self.pdf), "filename": self.pdf.name, "sha256": self.before},
            "page": 1, "state": old}), encoding="utf-8")
        self.window.load_session_path(legacy)
        self.assertEqual(self.window.tabs.count(), 2)
        self.assertEqual(session_state_data(self.window.edit_state()), migrated_data)
        self.window.place_region("highlight", pymupdf.Rect(20, 150, 80, 180))
        self.window.context.guides[0] = {"x": [30], "y": [40]}
        state = self.window.edit_state()
        session = self.folder / "work.velum"
        with patch("velum.app.QFileDialog") as dialog, patch("velum.app.QMessageBox.information"):
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.selectedFiles.return_value = [str(session)]
            self.assertTrue(self.window.save_session())
        payload = json.loads(session.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 2)
        self.assertNotIn("guides", payload["state"])
        self.window.load_session_path(session)
        self.assertEqual(self.window.edit_state(), state)
        self.assertEqual(self.window.context.guides, {})
        self.assertFalse(self.window.dirty)

    def test_units_geometry_rotations_and_no_rounding_drift(self):
        precision = self.window.precision
        self.assertEqual(precision.unit, "mm")
        self.assertAlmostEqual(points(25.4, "mm"), 72)
        for unit in ("mm", "cm", "in", "pt"):
            self.assertAlmostEqual(points(units(123.456789, unit), unit), 123.456789)
        for index in range(4):
            self.window.page_number.setValue(index + 1)
            page = self.window.document[index]
            visible = pymupdf.Rect(40, 60, 120, 90)
            rect = visible * page.derotation_matrix
            self.window.markups[index] = [{"rect": rect, "style": "highlight"}]
            self.window.refresh_preview()
            self.window.set_tool("edit")
            ref = {"type": "markup", "page": index, "item": self.window.markups[index][0]}
            self.window.page_view.set_selected_objects([ref])
            precision.unit_box.setCurrentText("pt")
            precision.geometry["X"].setValue(45.25)
            precision.apply_geometry("X")
            self.assertAlmostEqual((ref["item"]["rect"] * page.rotation_matrix).x0, 45.25)
            precision.geometry["W"].setValue(100)
            precision.apply_geometry("W")
            self.assertAlmostEqual((ref["item"]["rect"] * page.rotation_matrix).width, 100)
            previous = tuple(ref["item"]["rect"])
            for unit in ("mm", "cm", "in", "pt"):
                precision.unit_box.setCurrentText(unit)
            self.assertEqual(tuple(ref["item"]["rect"]), previous)
            visible_point = pymupdf.Point(30, 70)
            canonical = visible_point * page.derotation_matrix
            display = QPointF(visible_point.x*self.window.zoom, visible_point.y*self.window.zoom)
            actual = self.window.page_view._display_point_to_pdf(display)
            self.assertAlmostEqual(actual.x, canonical.x)
            self.assertAlmostEqual(actual.y, canonical.y)

    def test_group_geometry_clamping_and_ctrl_arrow(self):
        window = self.window
        window.show()
        window.place_region("highlight", pymupdf.Rect(20, 100, 60, 130))
        window.place_region("strikeout", pymupdf.Rect(100, 150, 140, 170))
        window.set_tool("edit")
        refs = [{"type": "markup", "page": 0, "item": item} for item in window.markups[0]]
        window.page_view.set_selected_objects(refs)
        window.precision.unit_box.setCurrentText("pt")
        window.precision.geometry["X"].setValue(390)
        window.precision.apply_geometry("X")
        self.assertEqual(window.markups[0][1]["rect"].x1, 400)
        self.assertEqual(window.markups[0][1]["rect"].x0-window.markups[0][0]["rect"].x0, 80)
        self.assertFalse(window.precision.geometry["W"].isEnabled())
        window.page_view.setFocus()
        self.app.processEvents()
        x = window.markups[0][0]["rect"].x0
        QTest.keyClick(window.page_view, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(window.markups[0][0]["rect"].x0, x-0.25)
        QTest.keyClick(window.page_view, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(window.markups[0][0]["rect"].x0, x-5.25)

    def test_rulers_follow_scroll_zoom_fit_and_units(self):
        window = self.window
        window.show()
        window.zoom = 4
        window.show_page(1)
        self.app.processEvents()
        ruler = window.precision.horizontal
        origin = ruler.origin()
        viewport_origin = ruler.mapFromGlobal(window.scroll_area.viewport().mapToGlobal(QPointF(0, 0)))
        self.assertAlmostEqual(origin, viewport_origin.x(), delta=0.51)
        window.scroll_area.horizontalScrollBar().setValue(150)
        self.assertAlmostEqual(ruler.origin(), origin-150, delta=0.51)
        for zoom in (0.5, 1, 2, 4):
            window.zoom = zoom
            window.show_page(1)
            major, minor = tick_steps("mm", zoom)
            self.assertGreaterEqual(major*points(1, "mm")*zoom, 55)
            self.assertGreaterEqual(minor*points(1, "mm")*zoom, 4)
            mark = ruler.origin() + points(50, "mm")*zoom
            canvas_mark = ruler.mapFromGlobal(window.page_view.mapToGlobal(QPointF(points(50, "mm")*zoom, 0))).x()
            self.assertAlmostEqual(mark, canvas_mark, delta=0.01)
        window.fit_view(True)
        self.assertGreater(window.zoom, 0)
        window.fit_view(False)
        self.assertLessEqual(window.page_view.height(), window.scroll_area.viewport().height()+2)

    def test_guides_grid_are_view_only_and_document_local(self):
        precision, window = self.window.precision, self.window
        state = window.edit_state()
        precision.active_guide = ("x", None)
        precision.move_guide(QPointF(100*window.zoom, 100*window.zoom), True)
        self.assertEqual(precision.guides()["x"], [100])
        precision.active_guide = ("x", 0)
        precision.move_guide(QPointF(105*window.zoom, 100*window.zoom), True)
        self.assertEqual(precision.guides()["x"], [105])
        precision.set_option("show_grid", True)
        precision.set_option("snap_grid", True)
        self.assertEqual(window.edit_state(), state)
        self.assertFalse(window.dirty)
        with window.processed_document() as doc:
            rendered = doc[0].get_pixmap().samples
        precision.set_option("show_grid", False)
        with window.processed_document() as doc:
            self.assertEqual(doc[0].get_pixmap().samples, rendered)
        original = window.context
        window.load_pdf_path(self.pdf)
        self.assertFalse(window.context.guides)
        self.assertFalse(window.context.vector_geometry)
        window.tabs.setCurrentIndex(0)
        self.assertIs(window.context, original)
        precision.active_guide = ("x", 0)
        precision.move_guide(QPointF(-50, -50), True)
        self.assertFalse(precision.guides()["x"])

    def test_vector_cache_snap_priority_threshold_grid_and_object_edges(self):
        precision = self.window.precision
        targets = vector_targets(self.window.document[0])
        self.assertIn(50, targets[0])
        self.assertIn(100, targets[1])
        self.assertIn(200, targets[0])
        with patch("velum.precision.vector_targets", wraps=vector_targets) as extractor:
            for _ in range(10):
                precision.targets()
            self.assertEqual(extractor.call_count, 1)
        precision.guides()["x"].append(52)
        self.assertEqual(precision.snap_point(pymupdf.Point(50.5, 102)).x, 52)
        precision.clear_guides()
        self.assertEqual(precision.snap_point(pymupdf.Point(50.5, 102)).x, 50)
        self.assertEqual(precision.snap_point(pymupdf.Point(2, 80)).x, 0)
        self.window.zoom = 8
        self.assertEqual(precision.snap_point(pymupdf.Point(51, 80)).x, 51)
        self.window.zoom = 1
        ref = self.add_text()
        self.assertEqual(precision.snap_point(pymupdf.Point(81, 250)).x, 80)
        precision.smart_snap = False
        precision.snap_grid = True
        precision.spacing = points(2, "mm")
        expected = precision.spacing*10
        self.assertAlmostEqual(precision.snap_point(pymupdf.Point(expected+1, expected+1)).x, expected, places=5)
        self.assertEqual(snap_axis([10], [(11,), (10,)], 2), (1, 11))

    def test_quick_text_small_boxes_rotations_page_bounds_and_history(self):
        for index in range(4):
            self.window.page_number.setValue(index+1)
            page = self.window.document[index]
            visible = pymupdf.Point(page.rect.width-5, page.rect.height-5)
            point = visible * page.derotation_matrix
            def enter(dialog):
                dialog.text_editor.setPlainText("ABC\nXYZ")
                dialog.accept()
                return dialog.result()
            with patch.object(AddTextDialog, "exec", enter):
                self.window.place_region("quick", point)
            item = self.window.added_text[index][0]
            rect = item["rect"] * page.rotation_matrix
            self.assertLess(rect.width, 80)
            self.assertLess(rect.height, 80)
            self.assertTrue(page.rect.contains(rect))
            self.assertIn("html", item)
            self.window.step_history(-1)
            self.assertFalse(self.window.added_text.get(index))
            self.window.step_history(1)
            self.assertEqual(self.window.added_text[index][0]["text"], "ABC\nXYZ")

    def test_mouse_rectangle_snaps_and_strikeout_is_visible_horizontal_when_rotated(self):
        window = self.window
        window.show()
        precision = window.precision
        precision.guides()["x"].append(80)
        precision.guides()["y"].append(120)
        window.set_tool("redact")
        self.app.processEvents()
        first = QPoint(round(81*window.zoom), round(121*window.zoom))
        last = QPoint(round(150*window.zoom), round(140*window.zoom))
        QTest.mousePress(window.page_view, Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(window.page_view, last)
        QTest.mouseRelease(window.page_view, Qt.MouseButton.LeftButton, pos=last)
        self.assertAlmostEqual(window.selections[0][0].x0, 80)
        self.assertAlmostEqual(window.selections[0][0].y0, 120)
        self.assertFalse(precision.snap_lines)
        window.selections = {}
        for index in range(4):
            window.page_number.setValue(index+1)
            page = window.document[index]
            visible = pymupdf.Rect(100, 220, 180, 240)
            window.place_region("strikeout", visible * page.derotation_matrix)
        with window.processed_document() as doc:
            for page in doc:
                line = next(d for d in page.get_drawings() if abs((d.get("width") or 0)-0.8) < 0.001)
                first, last = line["items"][0][1:3]
                first, last = first*page.rotation_matrix, last*page.rotation_matrix
                self.assertAlmostEqual(first.y, 230)
                self.assertAlmostEqual(last.y, 230)

    def test_signature_and_mark_geometry_preserve_shape_and_fit(self):
        from velum.app import render_choice_mark
        window = self.window
        image = render_choice_mark("check", 12, pymupdf.Rect(0, 0, 100, 50), 0)
        signature = {"rect": pymupdf.Rect(50, 200, 150, 250), "image": image}
        window.signatures[0] = [signature]
        window.refresh_preview()
        window.set_tool("edit")
        window.page_view.set_selected_objects([{"type": "signature", "page": 0, "item": signature}])
        precision = window.precision
        precision.unit_box.setCurrentText("pt")
        precision.geometry["W"].setValue(200)
        precision.apply_geometry("W")
        self.assertAlmostEqual(signature["rect"].width/signature["rect"].height, 2, places=2)
        mark = {"rect": pymupdf.Rect(200, 100, 240, 140), "style": "check", "size": 12,
                "image": render_choice_mark("check", 12, pymupdf.Rect(200, 100, 240, 140), 0)}
        window.choice_marks[0] = [mark]
        window.refresh_preview()
        window.page_view.set_selected_objects([{"type": "mark", "page": 0, "item": mark}])
        previous = tuple(mark["rect"])
        with patch("velum.app.QMessageBox.warning"):
            precision.geometry["W"].setValue(1)
            precision.apply_geometry("W")
        self.assertEqual(tuple(mark["rect"]), previous)


if __name__ == "__main__":
    unittest.main()
