"""Visible-page measurements, cached vector snapping, rulers and geometry controls."""
from bisect import bisect_left, bisect_right
from math import ceil, floor, isfinite

import pymupdf
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QGridLayout, QLabel, QMessageBox, QToolBar, QWidget,
)

UNITS = {"mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72.0, "pt": 1.0}


def points(value, unit):
    return value * UNITS[unit]


def units(value, unit):
    return value / UNITS[unit]


def object_rect(ref):
    return ref["item"] if ref["type"] == "redact" else ref["item"]["rect"]


def group_rect(rects):
    return pymupdf.Rect(min(r.x0 for r in rects), min(r.y0 for r in rects),
                        max(r.x1 for r in rects), max(r.y1 for r in rects))


def vector_targets(page):
    """Only axis-aligned source vectors; raster pages produce no invented targets."""
    xs, ys = set(), set()
    matrix = page.rotation_matrix
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "re":
                rect = item[1] * matrix
                xs.update((rect.x0, rect.x1))
                ys.update((rect.y0, rect.y1))
            elif item[0] == "l":
                first, last = item[1] * matrix, item[2] * matrix
                if abs(first.x - last.x) <= 0.1 and abs(first.y - last.y) > 0.1:
                    xs.add((first.x + last.x) / 2)
                if abs(first.y - last.y) <= 0.1 and abs(first.x - last.x) > 0.1:
                    ys.add((first.y + last.y) / 2)
    return tuple(sorted(xs)), tuple(sorted(ys))


def snap_axis(probes, targets, threshold):
    """Priority first, then nearest distance; sorted targets avoid full-page scans."""
    for values in targets:
        best = None
        for probe in probes:
            for value in values[bisect_left(values, probe - threshold):bisect_right(values, probe + threshold)]:
                candidate = (abs(value - probe), value, value - probe)
                if best is None or candidate < best:
                    best = candidate
        if best is not None:
            return best[2], best[1]
    return 0.0, None


def tick_steps(unit, zoom):
    base = 1.0
    while base * UNITS[unit] * zoom < 55:
        for multiplier in (2, 5, 10):
            if base * multiplier * UNITS[unit] * zoom >= 55:
                base *= multiplier
                break
        else:
            base *= 10
    minor = base / 10
    if minor * UNITS[unit] * zoom < 4:
        minor = base / 5
    if minor * UNITS[unit] * zoom < 4:
        minor = base / 2
    return base, minor


class Ruler(QWidget):
    def __init__(self, controller, horizontal):
        super().__init__()
        self.controller, self.horizontal = controller, horizontal
        self.dragging = False
        self.setMouseTracking(True)
        if horizontal:
            self.setFixedHeight(27)
        else:
            self.setFixedWidth(36)
        self.setToolTip("Drag onto the page to create a guide. Drag a guide off the page to remove it.")

    def origin(self):
        canvas = self.controller.window.page_view
        # Rulers and canvas are siblings, so map through global coordinates.
        origin = self.mapFromGlobal(canvas.mapToGlobal(QPointF(0, 0)))
        return (origin.x() - canvas.pixmap_origin[0] if self.horizontal else
                origin.y() - canvas.pixmap_origin[1])

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        controller = self.controller
        window = controller.window
        if window.document is None:
            return
        zoom, unit = window.zoom, controller.unit
        major, minor = tick_steps(unit, zoom)
        origin = self.origin()
        extent = self.width() if self.horizontal else self.height()
        page = window.document[window.page_number.value() - 1]
        length = page.rect.width if self.horizontal else page.rect.height
        first = max(0, floor(-origin / (zoom * UNITS[unit] * minor)))
        last = min(ceil(length / (UNITS[unit] * minor)), ceil((extent - origin) / (zoom * UNITS[unit] * minor)))
        painter.setPen(self.palette().text().color())
        font = painter.font()
        font.setPointSizeF(7.5)
        painter.setFont(font)
        for index in range(first, last + 1):
            value = index * minor
            position = origin + value * UNITS[unit] * zoom
            is_major = abs(value / major - round(value / major)) < 1e-5
            size = 11 if is_major else 6
            if self.horizontal:
                painter.drawLine(QPointF(position, self.height()), QPointF(position, self.height() - size))
                if is_major:
                    painter.drawText(QPointF(position + 2, 11), f"{value:g}")
            else:
                painter.drawLine(QPointF(self.width(), position), QPointF(self.width() - size, position))
                if is_major:
                    painter.drawText(QPointF(1, position + 10), f"{value:g}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.controller.can_edit_view():
            self.dragging = True
            self.controller.active_guide = ("y" if self.horizontal else "x", None)
            self.grabMouse()

    def mouseMoveEvent(self, event):
        if self.dragging:
            canvas = self.controller.window.page_view
            self.controller.move_guide(canvas.mapFromGlobal(event.globalPosition().toPoint()), False)

    def mouseReleaseEvent(self, event):
        if self.dragging:
            self.dragging = False
            self.releaseMouse()
            canvas = self.controller.window.page_view
            self.controller.move_guide(canvas.mapFromGlobal(event.globalPosition().toPoint()), True)


class PrecisionTools:
    def __init__(self, window, settings=None):
        self.window = window
        self.settings = settings or QSettings("Concordant Atelier", "VELUM")
        self.unit = self.settings.value("precision/unit", "mm")
        if self.unit not in UNITS:
            self.unit = "mm"
        self.show_grid = self.settings.value("precision/grid", False, type=bool)
        self.snap_grid = self.settings.value("precision/snap_grid", False, type=bool)
        self.smart_snap = self.settings.value("precision/smart_snap", True, type=bool)
        try:
            self.spacing = float(self.settings.value("precision/spacing", points(2, "mm")))
            if not isfinite(self.spacing) or not 0.5 <= self.spacing <= 720:
                raise ValueError()
        except (ValueError, TypeError):
            self.spacing = points(2, "mm")
        self.syncing = False
        self.cursor = None
        self.snap_lines = []
        self.active_guide = None
        self.guide_preview = None
        self.horizontal, self.vertical = Ruler(self, True), Ruler(self, False)
        self.frame = QWidget()
        layout = QGridLayout(self.frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.horizontal, 0, 1)
        layout.addWidget(self.vertical, 1, 0)
        layout.addWidget(window.scroll_area, 1, 1)
        layout.setRowStretch(1, 1)
        layout.setColumnStretch(1, 1)
        window.page_view.precision = self
        for bar in (window.scroll_area.horizontalScrollBar(), window.scroll_area.verticalScrollBar()):
            bar.valueChanged.connect(self.update_rulers)
        window.page_view.object_selection_changed.connect(self.refresh)

        toolbar = QToolBar("Precision", window)
        window.addToolBarBreak()
        window.addToolBar(toolbar)
        self.toolbar = toolbar
        self.unit_box = QComboBox()
        self.unit_box.addItems(list(UNITS))
        self.unit_box.setCurrentText(self.unit)
        self.unit_box.currentTextChanged.connect(self.set_unit)
        toolbar.addWidget(self.unit_box)
        self.geometry = {}
        for name in ("X", "Y", "W", "H"):
            toolbar.addWidget(QLabel(name))
            editor = QDoubleSpinBox()
            editor.setRange(0, 100000)
            editor.setDecimals(4)
            editor.setMaximumWidth(120)
            editor.editingFinished.connect(lambda key=name: self.apply_geometry(key))
            toolbar.addWidget(editor)
            self.geometry[name] = editor
        for label, attr in (("Show Grid", "show_grid"), ("Snap to Grid", "snap_grid"),
                             ("Smart Snap", "smart_snap")):
            action = toolbar.addAction(label)
            action.setCheckable(True)
            action.setChecked(getattr(self, attr))
            action.toggled.connect(lambda checked, key=attr: self.set_option(key, checked))
        self.spacing_box = QComboBox()
        for label, spacing in (("1 mm", points(1, "mm")), ("2 mm", points(2, "mm")),
                               ("5 mm", points(5, "mm")), ("10 mm", points(10, "mm")),
                               ("1/8 in", 9.0), ("1/4 in", 18.0)):
            self.spacing_box.addItem(label, spacing)
        closest = min(range(self.spacing_box.count()), key=lambda i: abs(self.spacing_box.itemData(i) - self.spacing))
        self.spacing_box.setCurrentIndex(closest)
        self.spacing = self.spacing_box.currentData()
        self.spacing_box.currentIndexChanged.connect(self.set_spacing)
        toolbar.addWidget(self.spacing_box)
        toolbar.addAction("Clear Page Guides", self.clear_guides)
        rulers = toolbar.addAction("Rulers")
        rulers.setCheckable(True)
        rulers.setChecked(True)
        rulers.toggled.connect(lambda on: (self.horizontal.setVisible(on), self.vertical.setVisible(on)))

    def can_edit_view(self):
        return self.window.document is not None and self.window.output_document is None

    def update_rulers(self, *args):
        self.horizontal.update()
        self.vertical.update()

    def set_unit(self, unit):
        self.unit = unit
        self.settings.setValue("precision/unit", unit)
        self.refresh()
        self.window.update_status()

    def set_option(self, key, value):
        setattr(self, key, value)
        name = {"show_grid": "grid", "snap_grid": "snap_grid", "smart_snap": "smart_snap"}[key]
        self.settings.setValue("precision/" + name, value)
        self.window.page_view.update()

    def set_spacing(self, index):
        self.spacing = self.spacing_box.itemData(index)
        self.settings.setValue("precision/spacing", self.spacing)
        self.window.page_view.update()

    def page_changed(self):
        self.cursor = None
        self.active_guide = None
        self.guide_preview = None
        self.snap_lines = []
        self.refresh()

    def refresh(self, *args):
        selected = self.window.page_view.selected_objects
        self.syncing = True
        try:
            visible = None
            if selected and self.window.document is not None:
                page = self.window.document[self.window.page_number.value() - 1]
                visible = group_rect([object_rect(ref) * page.rotation_matrix for ref in selected])
            for key, editor in self.geometry.items():
                editor.setEnabled(self.can_edit_view() and bool(selected) and (len(selected) == 1 or key in ("X", "Y")))
                if visible is not None:
                    value = {"X": visible.x0, "Y": visible.y0, "W": visible.width, "H": visible.height}[key]
                    editor.setValue(units(value, self.unit))
                else:
                    editor.setValue(0)
                editor.setSuffix(" " + self.unit)
        finally:
            self.syncing = False
        self.update_rulers()

    def apply_geometry(self, key):
        selected = self.window.page_view.selected_objects
        if self.syncing or not self.can_edit_view() or not selected:
            return
        page = self.window.document[self.window.page_number.value() - 1]
        visible = group_rect([object_rect(ref) * page.rotation_matrix for ref in selected])
        value = points(self.geometry[key].value(), self.unit)
        original = {"X": visible.x0, "Y": visible.y0, "W": visible.width, "H": visible.height}[key]
        # Do not convert rounded display values back into geometry unless edited.
        if abs(value - original) <= UNITS[self.unit] * 0.000051:
            return
        if key in ("X", "Y"):
            dx, dy = (value - visible.x0, 0) if key == "X" else (0, value - visible.y0)
            delta = pymupdf.Point(dx, dy) * page.derotation_matrix - pymupdf.Point(0, 0) * page.derotation_matrix
            self.window.set_tool("edit")
            self.window.nudge_selected(delta.x, delta.y)
        elif len(selected) == 1:
            if value <= 0:
                QMessageBox.warning(self.window, "Invalid dimensions", "Width and height must be positive.")
                self.refresh()
                return
            width, height = (value, visible.height) if key == "W" else (visible.width, value)
            if selected[0]["type"] == "signature":
                from PySide6.QtGui import QImage
                image = QImage.fromData(selected[0]["item"]["image"])
                ratio = image.width() / image.height()
                width, height = (width, width / ratio) if key == "W" else (height * ratio, height)
            width, height = min(width, page.rect.width), min(height, page.rect.height)
            if selected[0]["type"] == "signature":
                # Recompute from the requested size; both dimensions share one scale.
                w, h = (value, value / ratio) if key == "W" else (value * ratio, value)
                scale = min(1, page.rect.width / w, page.rect.height / h)
                width, height = w * scale, h * scale
                if min(width, height) < 6:
                    QMessageBox.warning(self.window, "Invalid dimensions", "Signature dimensions must be at least 6 pt.")
                    self.refresh()
                    return
            left, top = min(visible.x0, page.rect.x1 - width), min(visible.y0, page.rect.y1 - height)
            rect = pymupdf.Rect(left, top, left + width, top + height) * page.derotation_matrix
            self.window.change_object_geometry(selected[0], rect)
        self.refresh()

    def cursor_position(self, point):
        self.cursor = point
        self.window.update_status()

    def cursor_text(self):
        if self.cursor is None:
            return ""
        return f" | X {units(self.cursor.x, self.unit):.2f} {self.unit}  Y {units(self.cursor.y, self.unit):.2f} {self.unit}"

    def guides(self):
        if self.window.document is None:
            return {"x": [], "y": []}
        return self.window.context.guides.setdefault(self.window.page_number.value() - 1, {"x": [], "y": []})

    def clear_guides(self):
        if self.window.document is not None:
            self.window.context.guides.pop(self.window.page_number.value() - 1, None)
            self.active_guide = self.guide_preview = None
            self.window.page_view.update()

    def guide_hit(self, position):
        if not self.can_edit_view():
            return None
        canvas = self.window.page_view
        for axis, values in self.guides().items():
            pixel = position.x() if axis == "x" else position.y()
            origin = canvas.pixmap_origin[0 if axis == "x" else 1]
            for index, value in enumerate(values):
                if abs(value * canvas.zoom - origin - pixel) <= 4:
                    return axis, index
        return None

    def move_guide(self, position, finish):
        if self.active_guide is None or not self.can_edit_view():
            return
        canvas = self.window.page_view
        axis, index = self.active_guide
        visible = pymupdf.Point((position.x() + canvas.pixmap_origin[0]) / canvas.zoom,
                                (position.y() + canvas.pixmap_origin[1]) / canvas.zoom)
        inside = 0 <= visible.x <= canvas.page.rect.width and 0 <= visible.y <= canvas.page.rect.height
        value = visible.x if axis == "x" else visible.y
        self.guide_preview = (axis, value) if inside else None
        if finish:
            values = self.guides()[axis]
            if index is not None:
                if inside:
                    values[index] = value
                else:
                    values.pop(index)
            elif inside:
                values.append(value)
            self.active_guide = self.guide_preview = None
        canvas.update()

    def targets(self, exclude=()):
        window = self.window
        page_index = window.page_number.value() - 1
        page = window.document[page_index]
        result = {"x": [], "y": []}
        if self.smart_snap:
            context = window.context
            if page_index not in context.vector_geometry:
                context.vector_geometry[page_index] = vector_targets(page)
            vector_x, vector_y = context.vector_geometry[page_index]
            objects = []
            for collection in (window.added_text, window.choice_marks, window.signatures,
                               window.selections, window.markups):
                for item in collection.get(page_index, []):
                    if id(item) not in exclude:
                        objects.append((item if isinstance(item, pymupdf.Rect) else item["rect"]) * page.rotation_matrix)
            result["x"] = [tuple(sorted(self.guides()["x"])), vector_x, (0, page.rect.width),
                           tuple(sorted({v for r in objects for v in (r.x0, (r.x0+r.x1)/2, r.x1)}))]
            result["y"] = [tuple(sorted(self.guides()["y"])), vector_y, (0, page.rect.height),
                           tuple(sorted({v for r in objects for v in (r.y0, (r.y0+r.y1)/2, r.y1)}))]
        return result

    def snap(self, x_probes, y_probes, exclude=()):
        targets = self.targets(exclude)
        if self.snap_grid:
            for axis, probes in (("x", x_probes), ("y", y_probes)):
                targets[axis].append(tuple(sorted({round(p / self.spacing) * self.spacing for p in probes})))
        threshold = 6 / self.window.zoom
        dx, x = snap_axis(x_probes, targets["x"], threshold)
        dy, y = snap_axis(y_probes, targets["y"], threshold)
        self.snap_lines = [(axis, value) for axis, value in (("x", x), ("y", y)) if value is not None]
        return dx, dy

    def snap_point(self, point, exclude=()):
        if not self.can_edit_view():
            return point
        page = self.window.document[self.window.page_number.value() - 1]
        visible = point * page.rotation_matrix
        dx, dy = self.snap([visible.x], [visible.y], exclude)
        visible.x = min(max(visible.x + dx, 0), page.rect.width)
        visible.y = min(max(visible.y + dy, 0), page.rect.height)
        return visible * page.derotation_matrix

    def snap_move(self, rects, dx, dy, selected):
        page = self.window.document[self.window.page_number.value() - 1]
        shifted = [pymupdf.Rect(r.x0 + dx, r.y0 + dy, r.x1 + dx, r.y1 + dy) * page.rotation_matrix for r in rects]
        group = group_rect(shifted)
        sx, sy = self.snap([group.x0, (group.x0+group.x1)/2, group.x1],
                           [group.y0, (group.y0+group.y1)/2, group.y1],
                           {id(ref["item"]) for ref in selected})
        sx = min(max(sx, -group.x0), page.rect.width - group.x1)
        sy = min(max(sy, -group.y0), page.rect.height - group.y1)
        delta = pymupdf.Point(sx, sy) * page.derotation_matrix - pymupdf.Point(0, 0) * page.derotation_matrix
        return dx + delta.x, dy + delta.y

    def paint(self, painter):
        canvas = self.window.page_view
        zoom = canvas.zoom
        origin_x, origin_y = canvas.pixmap_origin
        width, height = canvas.page.rect.width, canvas.page.rect.height
        def line(axis, value, pen):
            painter.setPen(pen)
            if axis == "x":
                x = value * zoom - origin_x
                painter.drawLine(QPointF(x, 0), QPointF(x, canvas.height()))
            else:
                y = value * zoom - origin_y
                painter.drawLine(QPointF(0, y), QPointF(canvas.width(), y))
        if self.show_grid:
            spacing = self.spacing * max(1, ceil(5 / (self.spacing * zoom)))
            visible = canvas.visibleRegion().boundingRect()
            painter.save()
            painter.setClipRect(visible)
            for axis, low, high, limit in (("x", (visible.left()+origin_x)/zoom, (visible.right()+origin_x)/zoom, width),
                                           ("y", (visible.top()+origin_y)/zoom, (visible.bottom()+origin_y)/zoom, height)):
                for index in range(max(0, ceil(low / spacing)), min(floor(limit / spacing), floor(high / spacing)) + 1):
                    line(axis, index * spacing, QPen(QColor(100, 120, 140, 65), 1))
            painter.restore()
        for axis, values in self.guides().items():
            for value in values:
                line(axis, value, QPen(QColor(30, 130, 220, 160), 1, Qt.PenStyle.DashLine))
        for axis, value in self.snap_lines + ([self.guide_preview] if self.guide_preview else []):
            line(axis, value, QPen(QColor(0, 155, 150, 200), 1, Qt.PenStyle.DotLine))
