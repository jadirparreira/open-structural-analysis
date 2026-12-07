"""Calculator selectors that leave mouse-wheel scrolling to their container."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QScrollArea

from .profile_selector import ProfileComboBox
from .selector import SelectorComboBox


class _IgnoreWheel:
    def wheelEvent(self, event):
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                QCoreApplication.sendEvent(parent.viewport(), event)
                return
            parent = parent.parentWidget()
        event.ignore()


class CalculatorSelector(_IgnoreWheel, SelectorComboBox):
    pass


class CalculatorProfileSelector(_IgnoreWheel, ProfileComboBox):
    pass
