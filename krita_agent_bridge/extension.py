import json
import logging
import os
import time
import uuid

from krita import Extension, Krita
from PyQt5.QtCore import QCoreApplication, QLocale, QTimer
from PyQt5.QtWidgets import QMessageBox

from .canvas import Canvas, HISTORY_BYTES_LIMIT, HISTORY_PER_DOCUMENT
from .catalog import describe, validate
from .client import MAX_BYTES, PROTOCOL, BridgeError, atomic_json, data_home, fingerprint, uuid_text
from .diffusion import Diffusion
from . import documents, storage
from .version import VERSION


class AgentBridge(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.session = str(uuid.uuid4())
        self.folder = data_home() / "sessions" / self.session
        self.timer = None
        self.cleanup = None
        self.busy = False
        self.last_heartbeat = 0
        self.canvas = Canvas()
        self.diffusion = Diffusion(self.canvas)

    def setup(self):
        if self.timer:
            return
        for name in ("inbox", "receipts"):
            (self.folder / name).mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.folder / "live").touch()
        self.cleanup = storage.start_session(self.folder)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        QCoreApplication.instance().aboutToQuit.connect(self.shutdown)

    def createActions(self, window):
        chinese = QLocale().language() == QLocale.Chinese
        label = "连接状态" if chinese else "Connection status"
        message = "本机命令接口已启动。" if chinese else "The local command interface is running."
        action = window.createAction("krita_agent_bridge_status", "Krita Agent Bridge · " + label, "tools/scripts")
        action.triggered.connect(lambda: QMessageBox.information(
            window.qwindow(), "Krita Agent Bridge", f"{message}\nVersion: {VERSION}\nSession: {self.session}"))

    def shutdown(self):
        if self.timer:
            self.timer.stop()
        if self.cleanup is not None:
            self.cleanup.close()
            self.cleanup = None
        # Release retained native node and document wrappers while Krita's
        # engine is still available, before Python/Qt teardown.
        self.canvas.clear_history()
        from .layer_style import clear_session as clear_style_cache
        from .editing import clear_clipboard_state
        clear_style_cache()
        clear_clipboard_state()
        documents.clear_session()
        (self.folder / "live").unlink(missing_ok=True)
        storage.mark_closed(self.folder)

    def dispatch(self, method, params):
        validate(method, params)
        if method == "status":
            app = Krita.instance()
            doc = app.activeDocument()
            try:
                ai = self.diffusion.ai_status({}, include_styles=params.get("include_styles", True))
            except Exception as exc:
                ai = {"ready": False, "state": "adapter_error", "error": str(exc)}
            return {"version": VERSION, "protocol": PROTOCOL, "session": self.session,
                    "krita": app.version(), "document": documents.document_id(doc) if doc else None,
                    "history": {"per_document": HISTORY_PER_DOCUMENT, "shared_bytes": HISTORY_BYTES_LIMIT},
                    "ai": ai}
        if method == "describe":
            return describe(params)
        if method in documents.METHODS:
            return documents.call(method, params)
        if method in self.canvas.methods:
            return self.canvas.call(method, params)
        if method in self.diffusion.methods:
            return self.diffusion.call(method, params)
        raise BridgeError("unknown_method", "Unknown method. Use describe for the supported operations.")

    def process_file(self, path):
        request_id = uuid_text(path.stem)
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Oversize request")
        req = json.loads(path.read_text(encoding="utf-8"))
        params = req["params"]
        method = req["method"]
        digest = fingerprint(method, params)
        receipt = self.folder / "receipts" / path.name
        if receipt.exists():
            # A previous attempt either finished or started. Never repeat a mutation.
            return
        atomic_json(receipt, {"digest": digest})
        response = {"id": request_id, "session": self.session}
        try:
            if req.get("protocol") != PROTOCOL or req["id"] != request_id:
                raise BridgeError("invalid_request", "Invalid protocol or request ID.")
            if time.time() >= req["expires"]:
                raise BridgeError("expired", "Request expired before it started.")
            if not isinstance(method, str) or not isinstance(params, dict):
                raise ValueError("Expected a method name and JSON object.")
            result = self.dispatch(method, params)
            json.dumps(result, allow_nan=False)
            response.update(ok=True, result=result)
        except Exception as exc:
            if isinstance(exc, (ValueError, KeyError, TypeError)):
                code = "invalid_params"
            elif isinstance(exc, FileExistsError):
                code = "file_exists"
            else:
                code = "operation_failed"
            response.update(ok=False, error={"code": getattr(exc, "code", code),
                                             "message": str(exc) or type(exc).__name__})
        atomic_json(receipt, {"digest": digest, "response": response})

    def tick(self):
        if self.busy:
            return
        self.busy = True
        try:
            if time.monotonic() - self.last_heartbeat >= 2:
                (self.folder / "live").touch()
                self.last_heartbeat = time.monotonic()
                self.canvas.prune_history(documents.prune_closed())
            inbox = self.folder / "inbox"
            with os.scandir(inbox) as files:
                path = next((inbox / e.name for e in files if e.name.endswith(".json")), None)
            if path is not None:
                try:
                    self.process_file(path)
                finally:
                    path.unlink(missing_ok=True)
            elif self.cleanup is not None:
                next(self.cleanup, None)
        except Exception:
            logging.getLogger(__name__).exception("Krita Agent Bridge could not process its local queue")
        finally:
            self.busy = False
