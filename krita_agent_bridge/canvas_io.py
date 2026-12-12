"""PNG previews and no-overwrite exports, on Krita's UI thread."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from krita import InfoObject, Krita
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QImage, QPainter

from . import storage
from .client import BridgeError


def integers(value, length):
    if (not isinstance(value, (list, tuple)) or len(value) != length
            or any(type(item) is not int for item in value)):
        raise ValueError(f"Expected {length} integer coordinates")
    return value


def crop_rect(doc, params):
    bounds = QRect(0, 0, doc.width(), doc.height())
    rect = QRect(*integers(params["rect"], 4)) if "rect" in params else bounds
    if rect.isEmpty() or not bounds.contains(rect):
        raise ValueError("rect must be a non-empty [x,y,width,height] inside the canvas")
    return rect


def dims(rect):
    return [rect.x(), rect.y(), rect.width(), rect.height()]


def fresh_path(params, suffix, optional=False):
    if optional and "path" not in params:
        return storage.preview_path()
    path = Path(params["path"])
    if not path.is_absolute() or path.suffix.lower() != suffix or not path.parent.is_dir():
        raise ValueError(f"path must be an absolute {suffix} path in an existing directory")
    if path.exists() or path.is_symlink():
        raise BridgeError("file_exists", "Output exists; choose a new filename")
    return path


@contextmanager
def output_file(final):
    # The temporary directory is on the same volume. Publish only a completed file.
    with tempfile.TemporaryDirectory(prefix=".krita-art-", dir=final.parent) as directory:
        staging = Path(directory) / final.name
        yield staging
        if not staging.is_file() or not staging.stat().st_size:
            raise ValueError("Krita did not produce an output file")
        if os.name == "nt":
            os.rename(staging, final)  # Windows rejects an existing destination.
        else:
            os.link(staging, final)
    storage.note_output(final)


def png_image(doc, layer, rect):
    doc.waitForDone()
    if layer is None:
        image = doc.projection(*dims(rect))
    elif layer.layerStyleToAsl():
        # Krita composites a node's own FX into its parent. Its raw
        # projectionPixelData and Node.save omit that last composition.
        app = Krita.instance()
        scratch = app.createDocument(doc.width(), doc.height(), "Layer preview", doc.colorModel(),
                                     doc.colorDepth(), doc.colorProfile(), doc.resolution())
        if not scratch:
            raise ValueError("Could not create a temporary layer preview")
        try:
            for child in scratch.rootNode().childNodes():
                child.setVisible(False)
            copy = layer.clone()
            if not copy or not scratch.rootNode().addChildNode(copy, None):
                raise ValueError("Could not render the styled layer")
            copy.setVisible(True)
            if doc.currentTime() != scratch.currentTime():
                scratch.setCurrentTime(doc.currentTime())
            scratch.refreshProjection()
            scratch.waitForDone()
            image = scratch.projection(*dims(rect))
        finally:
            scratch.close()
    elif (layer.colorModel() == "RGBA" and layer.colorDepth() == "U8"
          and layer.colorProfile() == "sRGB-elle-V2-srgbtrc.icc"):
        raw = bytes(layer.projectionPixelData(*dims(rect)))
        if len(raw) != rect.width() * rect.height() * 4:
            raise ValueError("This layer has no RGB projection")
        image = QImage(raw, rect.width(), rect.height(), rect.width() * 4,
                       QImage.Format_ARGB32).copy()
    else:
        # Use Krita's PNG color-management path for CMYK, float and other profiles.
        with tempfile.TemporaryDirectory(prefix="krita-art-layer-") as directory:
            path = str(Path(directory) / "layer.png")
            config = InfoObject()
            config.setProperty("forceSRGB", True)
            config.setProperty("alpha", True)
            app = Krita.instance()
            old = app.batchmode()
            try:
                app.setBatchmode(True)
                layer.save(path, doc.xRes() / 72., doc.yRes() / 72., config, rect)
            finally:
                app.setBatchmode(old)
            image = QImage(path)
    if image.isNull() or image.size() != rect.size():
        raise ValueError("Krita did not render the requested rectangle")
    return image


def preview_png(doc, layer, params, compare=False, optional=True):
    rect = crop_rect(doc, params)
    final = fresh_path(params, ".png", optional)
    image = png_image(doc, layer, rect)
    if "width" in params:
        width = params["width"]
        if type(width) is not int or not 1 <= width <= 16384:
            raise ValueError("width must be an integer from 1 to 16384")
        if width != image.width():
            if width * max(1, round(rect.height() * width / rect.width())) > 64_000_000:
                raise ValueError("Scaled preview exceeds 64 million pixels")
            image = image.scaledToWidth(width, Qt.SmoothTransformation)
    if compare:
        previous = Path(params["before"])
        if not previous.is_absolute() or previous.suffix.lower() != ".png":
            raise ValueError("before must be an absolute path to a previous preview PNG")
        before = QImage(str(previous), "PNG")
        if before.isNull() or before.size() != image.size():
            raise ValueError("Before and after previews must have the same dimensions")
        joined = QImage(image.width() * 2, image.height(), QImage.Format_ARGB32)
        joined.fill(Qt.transparent)
        painter = QPainter(joined)
        try:
            painter.drawImage(0, 0, before)
            painter.drawImage(image.width(), 0, image)
        finally:
            painter.end()
        image = joined
    with output_file(final) as path:
        if not image.save(str(path), "PNG"):
            raise OSError("Could not write preview")
    return {"path": str(final), "width": image.width(), "height": image.height(), "rect": dims(rect)}


def save_copy(doc, params):
    final = fresh_path(params, ".kra")
    with output_file(final) as path:
        # An export preserves the document URL and its unsaved-change status.
        old = doc.batchmode()
        try:
            doc.setBatchmode(True)
            doc.waitForDone()
            if not doc.exportImage(str(path), InfoObject()):
                raise OSError("Krita could not export the layered KRA")
        finally:
            doc.setBatchmode(old)
    return {"path": str(final)}
