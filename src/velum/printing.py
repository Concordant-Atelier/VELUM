"""Memory-only raster composition for authenticated, modification-restricted PDFs."""
from math import ceil, floor

import pymupdf
from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPen


def can_modify(document):
    return bool(document.permissions & pymupdf.PDF_PERM_MODIFY)


def print_dpi(document, requested=300):
    if not document.permissions & pymupdf.PDF_PERM_PRINT:
        raise PermissionError("This PDF does not permit printing.")
    if document.permissions & pymupdf.PDF_PERM_PRINT_HQ:
        return max(300, min(600, int(requested)))
    return max(1, min(150, int(requested)))


class RasterOutputPreview:
    """Mode marker: raster preview owns no modified PDF or temporary files."""
    def close(self):
        pass


def source_page_size(printer, page):
    """Best-effort paper negotiation; False means fit raster to selected paper.

    A driver's boolean result is not reliable evidence that equivalent paper is
    unavailable. Inspect dimensions with tolerance, never supported-size identity.
    """
    width, height = page.rect.width, page.rect.height
    short, long = min(width, height), max(width, height)
    tolerance = 2.0  # PDF points: accommodates sub-millimetre driver rounding.
    size = None
    for standard in (QPageSize.PageSizeId.Letter, QPageSize.PageSizeId.A4):
        candidate = QPageSize(standard)
        dimensions = candidate.size(QPageSize.Unit.Point)
        if abs(short-dimensions.width()) <= tolerance and abs(long-dimensions.height()) <= tolerance:
            size = candidate
            break
    if size is None:
        size = QPageSize(QSizeF(short, long), QPageSize.Unit.Point,
                         "PDF page", QPageSize.SizeMatchPolicy.FuzzyMatch)
    orientation = QPageLayout.Orientation.Landscape if width > height else QPageLayout.Orientation.Portrait
    original = QPageLayout(printer.pageLayout())
    layout = QPageLayout(original)
    layout.setPageSize(size)
    layout.setOrientation(orientation)
    def matches():
        actual = printer.pageLayout().fullRect(QPageLayout.Unit.Point)
        return abs(actual.width()-width) <= tolerance and abs(actual.height()-height) <= tolerance

    printer.setPageLayout(layout)
    if matches():
        return True
    # Some Windows drivers reject a whole layout but accept standard size and
    # orientation independently. These are requests, not prerequisites for print.
    printer.setPageSize(size)
    printer.setPageOrientation(orientation)
    if matches():
        return True
    # Keep the selected device's paper if source media is unavailable. Preserve
    # source orientation where accepted; all content will be fitted, not clipped.
    printer.setPageLayout(original)
    printer.setPageOrientation(orientation)
    return False


def fitted_print_rect(image, printable_area):
    """Centered proportional target with QPrinter fullPage=False's local origin."""
    if printable_area.width() <= 0 or printable_area.height() <= 0:
        raise RuntimeError("The printer has no valid printable area.")
    scale = min(printable_area.width()/image.width(), printable_area.height()/image.height())
    width, height = image.width()*scale, image.height()*scale
    return QRectF((printable_area.width()-width)/2, (printable_area.height()-height)/2,
                  width, height)


def render_flattened_page(document, page_index, state, dpi=150, *, redact=True, for_print=False):
    """Return only opaque final pixels. Never update source pages or PDF widgets."""
    if for_print:
        dpi = print_dpi(document, dpi)
    page = document[page_index]
    scale = dpi / 72
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB,
                             alpha=False)
    image = QImage(bytes(pixmap.samples), pixmap.width, pixmap.height, pixmap.stride,
                   QImage.Format.Format_RGB888).copy().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise MemoryError("The page is too large to render for printing.")

    def display(rect):
        visible = rect * page.rotation_matrix
        return QRectF(visible.x0 * scale - pixmap.x, visible.y0 * scale - pixmap.y,
                      visible.width * scale, visible.height * scale)

    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Pending native values are painted as appearances, not written to widgets.
        for widget in page.widgets() or ():
            if widget.field_name not in state["form_values"]:
                continue
            rect = display(widget.rect)
            painter.save()
            painter.setClipRect(rect)
            fill = widget.fill_color
            background = QColor.fromRgbF(*fill[:3]) if fill and len(fill) >= 3 else QColor("white")
            painter.fillRect(rect.adjusted(scale, scale, -scale, -scale), background)
            painter.setPen(QColor(0, 0, 0, 255))
            value = state["form_values"][widget.field_name]
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
                if value:
                    painter.setPen(QPen(QColor("black"), max(1, 1.2 * scale)))
                    inset = rect.adjusted(rect.width()*.2, rect.height()*.2, -rect.width()*.2, -rect.height()*.2)
                    painter.drawLine(inset.topLeft(), inset.bottomRight())
                    painter.drawLine(inset.bottomLeft(), inset.topRight())
            else:
                family = {"Helv": "Arial", "TiRo": "Times New Roman", "Cour": "Courier New"}.get(widget.text_font, "Arial")
                font = QFont(family)
                font.setPixelSize(max(1, round((widget.text_fontsize or 10) * scale)))
                painter.setFont(font)
                painter.drawText(rect.adjusted(2*scale, scale, -2*scale, -scale),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
                                 str(value or ""))
            painter.restore()

        for item in state.get("markups", {}).get(page_index, []):
            rect = display(item["rect"])
            if item["style"] == "highlight":
                painter.fillRect(rect, QColor(255, 255, 0, 77))
            else:
                painter.setPen(QPen(QColor(38, 38, 38), .8 * scale))
                painter.drawLine(QPointF(rect.left(), rect.center().y()), QPointF(rect.right(), rect.center().y()))
        for collection in ("added_text", "choice_marks", "signatures"):
            for item in state[collection].get(page_index, []):
                picture = QImage.fromData(item["image"])
                if picture.isNull():
                    raise ValueError("An edit image could not be rendered.")
                rect = display(item["rect"])
                ratio = min(rect.width() / picture.width(), rect.height() / picture.height())
                width, height = picture.width() * ratio, picture.height() * ratio
                target = QRectF(rect.center().x()-width/2, rect.center().y()-height/2, width, height)
                painter.drawImage(target, picture)
        if redact:
            # Replace destination bytes, including antialiased edge pixels. QPrinter
            # receives this final opaque image, never source pixels plus overlays.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for rect in state["selections"].get(page_index, []):
                target = display(rect)
                left, top = floor(target.left()), floor(target.top())
                right, bottom = ceil(target.right()), ceil(target.bottom())
                painter.fillRect(QRectF(left, top, right-left, bottom-top), QColor(0, 0, 0, 255))
    finally:
        painter.end()
    # No alpha layer or recoverable source representation leaves the compositor.
    return image.convertToFormat(QImage.Format.Format_RGB888)
