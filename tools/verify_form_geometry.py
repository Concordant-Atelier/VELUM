"""Read-only precision acceptance for a supplied non-fillable form; never save it."""
import argparse
import json
import os
from pathlib import Path
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf
from PySide6.QtCore import QPointF, QSettings
from PySide6.QtWidgets import QApplication
from velum.app import VelumWindow, quick_text_rectangle, render_text, source_fingerprint
from velum.precision import units


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    before = source_fingerprint(args.pdf)
    app = QApplication([])
    with tempfile.TemporaryDirectory() as folder:
        window = VelumWindow(QSettings(str(Path(folder) / "prefs.ini"), QSettings.Format.IniFormat))
        window.load_pdf_path(args.pdf)
        assert window.document is not None
        fields = sum(len(list(page.widgets() or [])) for page in window.document)
        assert fields == 0, "This acceptance document contains native form widgets."
        page = window.document[0]
        targets = window.precision.targets()
        xs, ys = window.context.vector_geometry[0]
        assert len(xs) > 5 and len(ys) > 5, "No useful dense vector form geometry was found."
        # Test real boundaries with an offset within the screen-based snap radius.
        for x in xs[:10]:
            snapped = window.precision.snap_point(pymupdf.Point(x + 0.05, ys[0] + 0.05))
            assert abs(snapped.x - x) < 0.001
        cells = [(x0, x1, y0, y1) for x0, x1 in zip(xs, xs[1:])
                 for y0, y1 in zip(ys, ys[1:]) if 12 <= x1-x0 <= 70 and 10 <= y1-y0 <= 35]
        assert cells
        x0, x1, y0, y1 = cells[len(cells)//2]
        available = pymupdf.Rect(x0, y0, page.rect.x1, page.rect.y1) * page.derotation_matrix
        rect = quick_text_rectangle("12", "Arial", 6, available,
                                    page.rect * page.derotation_matrix, page.rotation_matrix)
        assert page.rect.contains(rect * page.rotation_matrix)
        assert (rect * page.rotation_matrix).width <= x1-x0
        assert (rect * page.rotation_matrix).height <= y1-y0
        render_text("12", "Arial", 6, rect, page.rotation)
        point = pymupdf.Point(x0, y0) * page.derotation_matrix
        for zoom in (0.5, 1, 2, 4):
            window.zoom = zoom
            window.show_page(1)
            visible = point * page.rotation_matrix
            result = window.page_view._display_point_to_pdf(QPointF(visible.x*zoom, visible.y*zoom))
            assert abs(result.x-point.x) < 0.001 and abs(result.y-point.y) < 0.001
        result = {"pages": window.document.page_count, "native_form_widgets": fields,
                  "page_points": list(page.rect), "page_mm": [units(page.rect.width, "mm"), units(page.rect.height, "mm")],
                  "vector_vertical_targets": len(xs), "vector_horizontal_targets": len(ys),
                  "representative_narrow_cell_points": [x1-x0, y1-y0],
                  "quick_text_fit": True, "snap_and_zoom_coordinates": True}
        if args.screenshot:
            window.resize(1280, 900)
            window.show()
            window.fit_view(False)
            app.processEvents()
            window.grab().save(str(args.screenshot))
        window.close()
        app.processEvents()
    result["source_sha256_unchanged"] = before == source_fingerprint(args.pdf)
    assert result["source_sha256_unchanged"]
    if args.report:
        args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
