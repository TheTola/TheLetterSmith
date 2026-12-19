"""Compact, accessible category controls for the stock artwork picker."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets


class StockCategoryFilters(QtWidgets.QWidget):
    changed = QtCore.Signal()
    expandedChanged = QtCore.Signal(bool)

    def __init__(self, categories, parent=None):
        super().__init__(parent)
        self.setObjectName("StockCategoryToolbar")
        self.toolbar = self
        self.buttons = {}
        self._columns = 0
        self._updating = False
        toolbar = QtWidgets.QHBoxLayout(self)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)
        self.toggle_button = QtWidgets.QToolButton()
        self.toggle_button.setText("Categories")
        self.toggle_button.setAccessibleName("Filter stock images by category")
        self.toggle_button.setCheckable(True)
        self.toggle_button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.toggle_button.setArrowType(QtCore.Qt.RightArrow)
        toolbar.addWidget(self.toggle_button)
        self.clear_button = QtWidgets.QToolButton()
        self.clear_button.setText("Clear")
        self.clear_button.setAccessibleName("Clear categories")
        self.clear_button.setToolTip("Clear category filters and keep the search text.")
        self.clear_button.setEnabled(False)
        toolbar.addWidget(self.clear_button)

        # The picker places this full-width panel below its search toolbar.
        self.panel = QtWidgets.QFrame(parent)
        self.panel.setObjectName("StockCategoryPanel")
        panel_layout = QtWidgets.QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(6, 4, 6, 4)
        panel_layout.setSpacing(4)
        options = QtWidgets.QHBoxLayout()
        options.addWidget(QtWidgets.QLabel("Combine categories:"))
        self.match_combo = QtWidgets.QComboBox()
        self.match_combo.setAccessibleName("Category matching")
        self.match_combo.addItem("Match all", "all")
        self.match_combo.addItem("Match any", "any")
        self.match_combo.setToolTip(
            "Match all finds artwork with every selected category. "
            "Match any finds artwork with at least one selected category."
        )
        self.match_combo.setEnabled(False)
        options.addWidget(self.match_combo)
        options.addStretch(1)
        panel_layout.addLayout(options)

        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._scroll.setFixedHeight(116)
        self._scroll.viewport().installEventFilter(self)
        self._choices = QtWidgets.QWidget()
        self._grid = QtWidgets.QGridLayout(self._choices)
        self._grid.setContentsMargins(0, 0, 4, 0)
        self._grid.setSpacing(5)
        self._grid.setAlignment(QtCore.Qt.AlignTop)
        self._scroll.setWidget(self._choices)
        panel_layout.addWidget(self._scroll)
        for category in sorted(categories, key=lambda value: value.name.casefold()):
            button = QtWidgets.QToolButton()
            button.setText(category.name.replace("&", "&&"))
            button.setAccessibleName(category.name)
            button.setToolTip(category.description)
            button.setCheckable(True)
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            button.toggled.connect(self._changed)
            self.buttons[category.identity] = button
        self.panel.setStyleSheet(
            "QToolButton{padding:4px 8px;border:1px solid palette(mid);border-radius:6px;}"
            "QToolButton:checked{background:palette(highlight);color:palette(highlighted-text);"
            "border-color:palette(highlight);}"
            "QToolButton:focus{border:2px solid palette(highlight);}"
        )
        self._columns = 0
        self._reflow()
        self.panel.hide()
        self.toggle_button.toggled.connect(self._set_expanded)
        self.clear_button.clicked.connect(self.clear)
        self.match_combo.currentIndexChanged.connect(self._changed)

    @property
    def selected_categories(self) -> tuple[str, ...]:
        return tuple(identity for identity, button in self.buttons.items() if button.isChecked())

    @property
    def match_mode(self) -> str:
        return self.match_combo.currentData()

    def clear(self):
        self._updating = True
        try:
            for button in self.buttons.values():
                button.setChecked(False)
        finally:
            self._updating = False
        self._changed()

    def _changed(self, *_args):
        if self._updating:
            return
        count = len(self.selected_categories)
        self.toggle_button.setText(f"Categories ({count})" if count else "Categories")
        selected = ", ".join(self.buttons[identity].accessibleName() for identity in self.selected_categories)
        self.toggle_button.setToolTip(selected or "Browse categories")
        self.toggle_button.setAccessibleDescription(selected or "All categories")
        self.clear_button.setEnabled(bool(count))
        self.match_combo.setEnabled(bool(count))
        self.changed.emit()

    def _set_expanded(self, expanded):
        self.panel.setVisible(expanded)
        self.toggle_button.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        if expanded:
            self._reflow()
        self.expandedChanged.emit(expanded)

    def _reflow(self):
        button_width = max((button.sizeHint().width() for button in self.buttons.values()), default=150)
        columns = max(1, min(4, self._scroll.viewport().width() // (button_width + self._grid.spacing())))
        if columns == self._columns:
            return
        self._columns = columns
        while self._grid.count():
            self._grid.takeAt(0)
        for number, button in enumerate(self.buttons.values()):
            self._grid.addWidget(button, number // columns, number % columns)
        for column in range(4):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        self._grid.invalidate()

    def eventFilter(self, watched, event):
        if watched is self._scroll.viewport() and event.type() == QtCore.QEvent.Resize:
            self._reflow()
        return super().eventFilter(watched, event)
