"""Text edits against the visible content of a Letter page."""
from __future__ import annotations

from dataclasses import dataclass
import re

from PySide6.QtGui import QTextCursor


@dataclass(frozen=True)
class TextEdit:
    start: int
    end: int
    text: str
    replacement: str


def find_text(text: str, query: str, *, match_case: bool) -> tuple[TextEdit, ...]:
    if not query:
        return ()
    return tuple(TextEdit(match.start(), match.end(), match.group(), "")
                 for match in re.finditer(re.escape(query), text, 0 if match_case else re.IGNORECASE))


def replace_text_ranges(editor, edits: tuple[TextEdit, ...]) -> None:
    """Apply reviewed Python offsets as one rich-text edit."""
    text = editor.toPlainText()
    ordered = sorted(edits, key=lambda edit: (edit.start, edit.end), reverse=True)
    previous = len(text) + 1
    for edit in ordered:
        if not (0 <= edit.start <= edit.end <= len(text) and edit.end <= previous
                and text[edit.start:edit.end] == edit.text):
            raise ValueError("The text changed. Review the current page before replacing it.")
        previous = edit.start
    # Qt cursor positions count UTF-16 code units.
    offsets = editor._python_to_qt_offsets(text)
    cursor = QTextCursor(editor.document())
    cursor.beginEditBlock()
    try:
        for edit in ordered:
            start, end = offsets[edit.start], offsets[edit.end]
            cursor.setPosition(start)
            if start != end:
                cursor.setPosition(offsets[edit.start + 1], QTextCursor.KeepAnchor)
            char_format = cursor.charFormat()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.KeepAnchor)
            if edit.replacement:
                cursor.insertText(edit.replacement, char_format)
            else:
                cursor.removeSelectedText()
    finally:
        cursor.endEditBlock()
