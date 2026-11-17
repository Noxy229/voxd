"""Non-modal, scrollable problem details and diagnostics."""
from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..config import LOG_PATH
from .theme import stylesheet
from .widgets import label


class ProblemDetails(QDialog):
    action_requested = Signal(str)

    def __init__(self, problem, palette):
        super().__init__()
        self.setWindowTitle("voxd — " + problem.title)
        self.setStyleSheet(stylesheet(palette))
        self.resize(520, 340)
        root = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("root")
        layout = QVBoxLayout(body)
        layout.setSpacing(16)
        layout.addWidget(label(problem.title, "title", wrap=True))
        layout.addWidget(label(problem.explanation, wrap=True))
        for index, step in enumerate(problem.steps, 1):
            layout.addWidget(label(f"{index}. {step}", wrap=True))
        layout.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll)
        buttons = QHBoxLayout()
        for title, callback in (
            ("Copy log path", lambda: QApplication.clipboard().setText(str(LOG_PATH))),
            ("Open log", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_PATH)))),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        root.addLayout(buttons)
        if problem.action in ("open_settings", "retry", "copy_command"):
            action = QPushButton({"open_settings": "Settings…", "retry": "Retry",
                                  "copy_command": "Copy command"}[problem.action])
            action.clicked.connect(lambda: self.action_requested.emit(problem.action))
            root.addWidget(action)
