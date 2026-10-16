"""Restricted Qt rich text shared by the editor, fitting and PDF image output."""
import html
import re
from html.parser import HTMLParser

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument,
    QTextListFormat, QTextOption,
)
from PySide6.QtWidgets import QFontComboBox, QDoubleSpinBox, QTextEdit, QToolBar


class SafeDocument(QTextDocument):
    def loadResource(self, kind, url):
        # Sessions and pasted text can never load network, filesystem or data resources.
        return None


class _TextHTML(HTMLParser):
    tags = {"html", "head", "meta", "style", "body", "p", "br", "span", "b", "strong",
            "i", "em", "u", "ul", "ol", "li"}
    properties = {"font-family", "font-size", "font-weight", "font-style", "text-decoration",
                  "text-align", "margin-top", "margin-bottom", "margin-left", "margin-right",
                  "text-indent", "-qt-block-indent", "-qt-list-indent", "white-space"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.in_head = False
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags:
            raise ValueError("Added Text contains unsupported rich-text content.")
        if tag == "head":
            self.in_head = True
        if tag == "style":
            self.in_style = True
            return
        if self.in_head:
            return
        clean = []
        for key, value in attrs:
            if key == "style":
                styles = []
                for rule in (value or "").split(";"):
                    prop, separator, val = rule.partition(":")
                    prop, val = prop.strip().lower(), val.strip()
                    if not separator or prop not in self.properties:
                        continue
                    if re.search(r"url\s*\(|expression|@|[<>\\]", val, re.I):
                        raise ValueError("External resources are not allowed in Added Text.")
                    if prop == "font-size":
                        match = re.fullmatch(r"(\d+(?:\.\d+)?)(pt|px)", val)
                        if not match or not 1 <= float(match[1]) <= 1400:
                            raise ValueError("Invalid rich-text font size.")
                    styles.append(prop + ":" + val)
                clean.append(('style', ';'.join(styles)))
            elif key in ("type", "start") and tag in ("ol", "ul", "li"):
                if not re.fullmatch(r"[a-zA-Z0-9-]{1,10}", value or ""):
                    raise ValueError("Invalid list settings.")
                clean.append((key, value))
            elif key == "align" and tag in ("p", "li", "body") and value in ("left", "center", "right"):
                clean.append((key, value))
            elif key not in ("dir",):
                raise ValueError(f"Unsupported rich-text attribute: {tag}/{key}.")
        attributes = ''.join(f' {key}="{html.escape(value, quote=True)}"' for key, value in clean)
        self.parts.append(f"<{tag}{attributes}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag not in self.tags:
            raise ValueError("Added Text contains unsupported rich-text content.")
        if tag == "head":
            self.in_head = False
            return
        if tag == "style":
            self.in_style = False
            return
        if not self.in_head and tag not in ("meta", "style", "br"):
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.in_head and not self.in_style:
            self.parts.append(html.escape(data))


def text_document(text, family, size, rich_html=None, device=None):
    doc = SafeDocument()
    if device is not None:
        doc.documentLayout().setPaintDevice(device)
    font = QFont(family)
    font.setPointSizeF(size)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(option)
    if rich_html is None:
        doc.setPlainText(text)
    else:
        if not isinstance(rich_html, str) or len(rich_html) > 2_000_000:
            raise ValueError("Invalid Added Text formatting.")
        parser = _TextHTML()
        parser.feed(rich_html)
        parser.close()
        doc.setHtml(''.join(parser.parts))
        if doc.toPlainText() != text:
            raise ValueError("Added Text formatting and its plain-text fallback disagree.")
    # Explicit black survives dark palettes and all supported formatting.
    cursor = QTextCursor(doc)
    cursor.select(QTextCursor.SelectionType.Document)
    black = QTextCharFormat()
    black.setForeground(QColor(0, 0, 0, 255))
    cursor.mergeCharFormat(black)
    maximum = size
    block = doc.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            maximum = max(maximum, iterator.fragment().charFormat().fontPointSize())
            iterator += 1
        block = block.next()
    dpi = device.logicalDpiY() if device is not None else 96
    doc.setIndentWidth(max(20, maximum * 2) * dpi / 72)
    return doc


def normalized_html(text, family, size, rich_html=None):
    return text_document(text, family, size, rich_html).toHtml()


class PlainPasteTextEdit(QTextEdit):
    internal_mime = "application/x-velum-rich-text"

    def createMimeDataFromSelection(self):
        data = super().createMimeDataFromSelection()
        data.setData(self.internal_mime, data.html().encode("utf-8"))
        return data

    def insertFromMimeData(self, source):
        if source.hasText():
            if source.hasFormat(self.internal_mime):
                try:
                    font = self.document().defaultFont()
                    safe = normalized_html(source.text(), font.family(), font.pointSizeF(),
                                           bytes(source.data(self.internal_mime)).decode("utf-8"))
                    self.textCursor().insertHtml(safe)
                    return
                except (ValueError, UnicodeError):
                    pass
            self.textCursor().insertText(source.text())

    def canInsertFromMimeData(self, source):
        return source.hasText()


class RichControls(QToolBar):
    """Selection formatting controls contained entirely inside the text dialog."""
    def __init__(self, editor, family, size, parent):
        super().__init__(parent)
        self.editor = editor
        self.setMovable(False)
        self.family = QFontComboBox()
        self.family.setMaximumWidth(175)
        self.family.setCurrentFont(QFont(family))
        self.addWidget(self.family)
        self.size = QDoubleSpinBox()
        self.size.setRange(4, 1000)
        self.size.setDecimals(2)
        self.size.setSuffix(" pt")
        self.size.setValue(size)
        self.addWidget(self.size)
        self.family.currentFontChanged.connect(self.set_family)
        self.size.valueChanged.connect(self.set_size)
        self.styles = []
        for label, shortcut, setter in (
            ("B", "Ctrl+B", lambda f, on: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)),
            ("I", "Ctrl+I", lambda f, on: f.setFontItalic(on)),
            ("U", "Ctrl+U", lambda f, on: f.setFontUnderline(on)),
        ):
            action = self.addAction(label)
            action.setCheckable(True)
            action.setShortcut(shortcut)
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            parent.addAction(action)
            action.triggered.connect(lambda on, apply=setter: self.style(apply, on))
            self.styles.append(action)
        for label, callback in (
            ("Bullets", lambda: self.list_style(QTextListFormat.Style.ListDisc)),
            ("Numbering", lambda: self.list_style(QTextListFormat.Style.ListDecimal)),
            ("Indent", lambda: self.indent(1)), ("Outdent", lambda: self.indent(-1)),
            ("Left", lambda: editor.setAlignment(Qt.AlignmentFlag.AlignLeft)),
            ("Center", lambda: editor.setAlignment(Qt.AlignmentFlag.AlignHCenter)),
            ("Right", lambda: editor.setAlignment(Qt.AlignmentFlag.AlignRight)),
        ):
            self.addAction(label, callback)
        editor.currentCharFormatChanged.connect(self.sync)

    def merge(self, fmt):
        self.editor.mergeCurrentCharFormat(fmt)
        self.editor.setFocus()

    def set_family(self, font):
        fmt = QTextCharFormat()
        fmt.setFontFamilies([font.family()])
        self.merge(fmt)

    def set_size(self, size):
        fmt = QTextCharFormat()
        fmt.setFontPointSize(size)
        self.merge(fmt)

    def style(self, setter, on):
        fmt = QTextCharFormat()
        setter(fmt, on)
        self.merge(fmt)

    def sync(self, fmt):
        for widget, value in ((self.family, fmt.font()), (self.size, fmt.fontPointSize())):
            blocked = widget.blockSignals(True)
            if widget is self.family:
                widget.setCurrentFont(value)
            elif value > 0:
                widget.setValue(value)
            widget.blockSignals(blocked)
        for action, checked in zip(self.styles, (fmt.fontWeight() >= QFont.Weight.Bold,
                                                fmt.fontItalic(), fmt.fontUnderline())):
            action.setChecked(checked)

    def list_style(self, style):
        cursor = self.editor.textCursor()
        current = cursor.currentList()
        cursor.beginEditBlock()
        if current is not None and current.format().style() == style:
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            block = self.editor.document().findBlock(start)
            while block.isValid() and block.position() <= end:
                if block.textList():
                    block.textList().remove(block)
                block = block.next()
        else:
            fmt = QTextListFormat()
            fmt.setStyle(style)
            fmt.setIndent(max(1, cursor.blockFormat().indent() + 1))
            cursor.createList(fmt)
        cursor.endEditBlock()
        self.editor.setFocus()

    def indent(self, delta):
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        listing = cursor.currentList()
        if listing is not None:
            fmt = listing.format()
            fmt.setIndent(max(1, fmt.indent() + delta))
            cursor.createList(fmt)
        else:
            fmt = QTextBlockFormat()
            fmt.setIndent(max(0, cursor.blockFormat().indent() + delta))
            cursor.mergeBlockFormat(fmt)
        cursor.endEditBlock()
        self.editor.setFocus()
