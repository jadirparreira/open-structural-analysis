"""Verification worker results must be applied on the GUI thread."""

import os
from threading import Event, get_ident
from time import monotonic
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QThread, QTimer
from PySide6.QtWidgets import QApplication

from osa.ui import verification_worker
from osa.ui.main_window import MainWindow


def _verified(*_args, **_kwargs):
    return {
        "results": {},
        "summary": {
            "total": 0,
            "with_routine": 0,
            "without_routine": 0,
            "approved": 0,
            "rejected": 0,
            "unverified": 0,
        },
    }


def test_verification_worker_completion_updates_ui_on_gui_thread(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(verification_worker, "verify_model", _verified)
    window = MainWindow()
    monkeypatch.setattr(window, "_confirm_pending_changes", lambda: True)
    window.model.analysis_results = [SimpleNamespace(model_revision=window.model.revision)]
    callback_threads = []
    monkeypatch.setattr(
        window,
        "refresh_scene",
        lambda **_kwargs: callback_threads.append(QThread.currentThread()),
    )
    monkeypatch.setattr(
        window.scene,
        "refresh_utilization_thermometer",
        lambda: callback_threads.append(QThread.currentThread()),
    )
    monkeypatch.setattr(
        window,
        "refresh_selected_property_panel",
        lambda _section: callback_threads.append(QThread.currentThread()),
    )
    monkeypatch.setattr(
        window.history,
        "append",
        lambda _message: callback_threads.append(QThread.currentThread()),
    )
    original_succeed = window.verification_panel.succeed

    def record_succeed(summary):
        callback_threads.append(QThread.currentThread())
        original_succeed(summary)

    monkeypatch.setattr(window.verification_panel, "succeed", record_succeed)

    window._start_verification()

    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(
        lambda: loop.quit() if window._verification_thread is None else None
    )
    poll.start()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    timeout.start(5000)
    loop.exec()
    poll.stop()
    timeout.stop()

    try:
        assert window._verification_thread is None
        assert callback_threads
        assert all(thread == app.thread() for thread in callback_threads)
    finally:
        window.close()
        app.processEvents()


def test_close_waits_for_verification_worker_before_releasing_window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    started, completed = Event(), Event()
    worker_threads = []

    def wait_until_close(*args, **kwargs):
        worker_threads.append(get_ident())
        started.set()
        if not completed.wait(5):
            raise TimeoutError("Tempo excedido no teste.")
        return _verified(*args, **kwargs)

    monkeypatch.setattr(verification_worker, "verify_model", wait_until_close)
    window = MainWindow()
    window.model.analysis_results = [SimpleNamespace(model_revision=window.model.revision)]
    confirmations = []

    def reject_close():
        confirmations.append(window._verification_thread)
        return False

    monkeypatch.setattr(window, "_confirm_pending_changes", reject_close)
    try:
        window._start_verification()
        deadline = monotonic() + 5
        while not started.is_set() and monotonic() < deadline:
            app.processEvents()
            started.wait(.01)
        assert started.is_set()
        assert worker_threads[0] != get_ident()
        assert not window.close()
        assert window._verification_thread is not None
        assert confirmations == []
        completed.set()
        loop = QEventLoop()
        poll = QTimer()
        poll.timeout.connect(lambda: loop.quit() if confirmations else None)
        poll.start(5)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        poll.stop()
        assert confirmations == [None]
        assert window._verification_thread is None
        assert window.verification_panel.status.text() == "Verificação concluída"
    finally:
        completed.set()
        deadline = monotonic() + 6
        while window._verification_thread is not None and monotonic() < deadline:
            app.processEvents()
            QThread.msleep(5)
        app.processEvents()
        monkeypatch.setattr(window, "_confirm_pending_changes", lambda: True)
        window.close()


def test_verification_failure_is_reported_and_releases_the_worker(monkeypatch, caplog):
    app = QApplication.instance() or QApplication([])

    def fail_once(*_args, **_kwargs):
        raise ValueError("resultado inválido para o teste")

    monkeypatch.setattr(verification_worker, "verify_model", fail_once)
    window = MainWindow()
    monkeypatch.setattr(window, "_confirm_pending_changes", lambda: True)
    window.model.analysis_results = [SimpleNamespace(model_revision=window.model.revision)]
    try:
        window._start_verification()
        deadline = monotonic() + 5
        while window._verification_thread is not None and monotonic() < deadline:
            app.processEvents()
            QThread.msleep(5)
        assert window._verification_thread is None
        assert "resultado inválido para o teste" in window.verification_panel.status.text()
        assert "resultado inválido para o teste" in caplog.text
        assert not window.model.verification_results
    finally:
        window.close()
        app.processEvents()
