"""Adapter for the local AI Diffusion 1.53 workflow builder and job signal."""

import hashlib
import ipaddress
import math
import sys
from copy import copy
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from PyQt5.QtCore import QByteArray, QRect, QUuid
from PyQt5.QtGui import QColorSpace, QImage, QImageReader

from .canvas import get_document, get_node, node_id
from .documents import document_id


def _rect(value, canvas):
    if (not isinstance(value, (tuple, list)) or len(value) != 4
            or any(type(n) is not int for n in value)):
        raise ValueError("Expected integer [x,y,width,height]")
    area = QRect(*value)
    if area.isEmpty() or not canvas.contains(area):
        raise ValueError("Rectangle must be nonempty and inside the canvas")
    return area


def _rgba8(surface):
    if surface.colorModel() != "RGBA" or surface.colorDepth() != "U8":
        raise ValueError("AI refinement requires an RGB/Alpha 8-bit document and target")


def _mask(doc, layer, spec):
    if not isinstance(spec, dict):
        raise ValueError("mask must be an object with a type")
    whole = QRect(0, 0, doc.width(), doc.height())
    kind = spec.get("type")
    if set(spec) - ({"type", "rect"} if kind == "rect" else {"type"}):
        raise ValueError("Unexpected field in mask; use type and, for rect, rect")
    if kind == "rect":
        rect = _rect(spec.get("rect"), whole)
        return rect, bytes([255]) * (rect.width() * rect.height())
    if kind == "selection":
        selection = doc.selection()
        if not selection:
            raise ValueError("Krita has no active selection")
        rect = QRect(selection.x(), selection.y(), selection.width(), selection.height())
        rect = rect.intersected(whole)
        values = bytes(selection.pixelData(*rect.getRect())) if not rect.isEmpty() else b""
    elif kind == "layer_alpha":
        rect = layer.bounds().intersected(whole)
        values = bytes(layer.projectionPixelData(*rect.getRect()))[3::4] if not rect.isEmpty() else b""
    else:
        raise ValueError("Supported mask types: layer_alpha, selection, rect")
    if len(values) != rect.width() * rect.height() or not any(values):
        raise ValueError("The edit mask is empty or incompatible")
    return rect, values


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _context_pixels(doc, layer, region):
    """BGRA/sRGB bytes used both to submit a context and to validate it later."""
    source = layer if layer is not None else doc
    if source.colorProfile() != "sRGB-elle-V2-srgbtrc.icc" or (layer is not None and layer.layerStyleToAsl()):
        from .canvas_io import png_image
        image = png_image(doc, layer, region).convertToFormat(QImage.Format_ARGB32)
        return QByteArray(image.constBits().asstring(image.sizeInBytes()))
    return layer.projectionPixelData(*region.getRect()) if layer is not None else doc.pixelData(*region.getRect())


def _visible_foreground(layer):
    """Walk above the target within its group and above each ancestor group."""
    current = layer
    while (parent := current.parentNode()) is not None:
        siblings = parent.childNodes()
        index = next(i for i, node in enumerate(siblings) if node_id(node) == node_id(current))
        for sibling in siblings[index + 1:]:
            if sibling.visible() and sibling.opacity() and not sibling.type().endswith("mask"):
                yield sibling
        current = parent


def _protect_foreground(doc, layer, area, mask):
    # Preserve pixels beneath visible foreground art, including semitransparent
    # edge pixels: a flattened canvas can otherwise bake actors into the backdrop.
    output = bytearray(mask)
    protected = 0
    for sibling in _visible_foreground(layer):
        # The raw node bounds and projection omit its own external FX.
        styled = bool(sibling.layerStyleToAsl())
        region = area if styled else area.intersected(sibling.bounds())
        if region.isEmpty():
            continue
        if not styled and sibling.colorModel() == "RGBA" and sibling.colorDepth() == "U8":
            pixels = bytes(sibling.projectionPixelData(*region.getRect()))
        else:
            from .canvas_io import png_image
            qimage = png_image(doc, sibling, region).convertToFormat(QImage.Format_ARGB32)
            pixels = qimage.constBits().asstring(qimage.byteCount())
        if len(pixels) != region.width() * region.height() * 4:
            raise ValueError("Cannot read foreground coverage; try layer context on the target alone")
        coverage = pixels[3::4]
        if not any(coverage):
            continue
        for row in range(region.height()):
            start = (region.y() - area.y() + row) * area.width() + region.x() - area.x()
            offset = row * region.width()
            for i, alpha in enumerate(coverage[offset:offset + region.width()]):
                if alpha and output[start + i]:
                    output[start + i] = 0
                    protected += 1
    if protected and not any(output):
        raise ValueError("Foreground covers this edit mask; use layer context to refine behind it")
    return bytes(output), protected


def _local(client):
    from ai_diffusion.backend.comfy_client import ComfyClient

    if not isinstance(client, ComfyClient):
        return False
    host = urlsplit(client.url).hostname
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def _styles(client):
    from ai_diffusion.backend.client import filter_supported_styles, resolve_arch
    from ai_diffusion.style import Styles

    # The layered Qwen architecture has a different output contract.
    available = [(s, resolve_arch(s, client)) for s in filter_supported_styles(Styles.list(), client)]
    return [(style, arch) for style, arch in available if arch.name != "qwen_l"]


def _reference(path):
    from ai_diffusion.image import Image

    if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_file():
        raise ValueError("Reference must be an existing absolute image path")
    reader = QImageReader(path)
    if bytes(reader.format()).lower() not in (b"png", b"jpeg", b"webp"):
        raise ValueError("Use a PNG, JPEG or WebP reference")
    reader.setAutoTransform(True)
    qimage = reader.read()
    if qimage.isNull():
        raise ValueError(f"Cannot read reference: {reader.errorString()}")
    if qimage.colorSpace().isValid():
        qimage.convertToColorSpace(QColorSpace(QColorSpace.SRgb))
    return Image(qimage.convertToFormat(QImage.Format_ARGB32))


def _encoder_catalog(work, models):
    """1.53 can prefer a 'krita'-named Qwen3 4B encoder over Qwen2.5-VL 7B."""
    from ai_diffusion.backend.resources import ResourceId, ResourceKind

    arch = work.models.version
    if not arch.is_qwen_like:
        return models
    encoder = models.for_arch(arch).text_encoder["qwen"]
    normalized = lambda name: "".join(ch for ch in name.lower() if ch.isalnum())
    if "qwen3" not in normalized(encoder):
        return models
    names = (models.node_inputs.options("CLIPLoader", "clip_name")
             + models.node_inputs.options("CLIPLoaderGGUF", "clip_name"))
    correct = next((name for name in names if "qwen25vl7b" in normalized(name)), None)
    if not correct:
        raise ValueError("Qwen Edit needs a Qwen2.5-VL 7B text encoder; the backend selected Qwen3")
    catalog = copy(models)
    key = ResourceId(ResourceKind.text_encoder, arch, "qwen").string
    catalog.resources = {**models.resources, key: correct}
    return catalog


def _candidate_workflow(work, models):
    from ai_diffusion.backend import workflow
    from ai_diffusion.backend.api import CustomWorkflowInput, WorkflowKind
    from ai_diffusion.image import Image

    graph = workflow.create(work, _encoder_catalog(work, models))
    # On a cache hit AI Diffusion 1.53 may receive no output ID and substitute
    # the last WebSocket image, even if it belonged to a different request.
    # Make just the terminal copy and delivery unique. The fixed-length UUID
    # selects up to 32 items from a batch of one, copying its sole image exactly.
    output = next(graph.find("ETN_SaveImageCache"))
    source = output.input("images")
    del graph.root[str(output.id)]
    count = graph.add("StringLength", 1, string=uuid4().hex)
    single = graph.add("ImageFromBatch", 1, image=source, batch_index=0, length=count)
    graph.send_image(single)
    # Carry our graph through the plugin's normal image upload and job queue.
    inputs = {}
    for node in graph.root.values():
        if node["class_type"] == "ETN_LoadImageCache":
            image_id = node["inputs"]["id"]
            inputs[image_id] = Image.from_bytes(graph.image_data[image_id])
            node.update(class_type="ETN_KritaImageLayer", inputs={"name": image_id})
    custom = CustomWorkflowInput(graph.root, inputs)
    return replace(work, kind=WorkflowKind.custom, custom_workflow=custom)


@dataclass
class Job:
    document: str
    layer: str
    parent: str
    size: tuple
    profile: str
    area: QRect
    mask: bytes
    context: str
    context_rect: QRect
    context_hash: str
    layer_hash: str
    count: int
    seed: int
    style: str
    protected: int
    original_pixels: str = ""
    key: str = field(default_factory=lambda: uuid4().hex)
    state: str = "queued"
    error: str = ""
    progress: float = 0.0
    active_id: str = ""
    candidates: list = field(default_factory=list)
    candidate_hashes: list = field(default_factory=list)
    applied: dict = field(default_factory=dict)

    def info(self):
        result = dict(job=self.key, document=self.document, layer=self.layer,
                      state=self.state, progress=self.progress, style=self.style, seed=self.seed,
                      bounds=list(self.area.getRect()), candidates=list(self.candidates),
                      protected_foreground_pixels=self.protected)
        if self.error:
            result["error"] = self.error
        return result


class Diffusion:
    methods = {"ai_status", "refine", "job_status", "cancel_job", "apply_result"}

    def __init__(self, canvas):
        self.canvas = canvas
        self.jobs = {}
        self.tasks = {}
        self.outputs = TemporaryDirectory(prefix="krita-art-candidates-")
        self.connection = None

    def call(self, method, params):
        if method not in self.methods:
            raise ValueError("Unknown diffusion method")
        return getattr(self, method)(params)

    def ai_status(self, params, *, include_styles=True):
        result, styles = self._availability()
        if include_styles:
            result["styles"] = [dict(id=s.filename, name=s.name, architecture=a.name, edit=a.supports_edit)
                                for s, a in styles]
        return result

    def _availability(self):
        module = sys.modules.get("ai_diffusion")
        version = getattr(module, "__version__", None)
        result = dict(ready=False, version=version, state="disabled")
        if not version:
            return result, []
        if version.split(".")[:2] != ["1", "53"]:
            return dict(result, state="unsupported_version"), []
        from ai_diffusion.model.root import root

        connection = getattr(root, "_connection", None)
        if not connection:
            return dict(result, state="initializing"), []
        result["state"] = connection.state.name
        if connection.state.name != "connected" or connection.error:
            if connection.error:
                result["error"] = str(connection.error)
            return result, []
        client = connection.client
        if not _local(client):
            return dict(result, state="local_comfyui_required"), []
        missing = [n for n in ("StringLength", "ImageFromBatch") if n not in client.models.node_inputs]
        if missing:
            return dict(result, state="missing_nodes", error="Missing built-in ComfyUI nodes: " + ", ".join(missing)), []
        if self.connection is not connection:
            self.connection = connection
            connection.message_received.connect(self._message)
            connection.state_changed.connect(self._connection_changed)
            connection.error_changed.connect(self._connection_changed)
        styles = _styles(client)
        result["ready"] = bool(styles)
        if not result["ready"]:
            result["state"] = "no_compatible_style"
        return result, styles

    def _connection_changed(self, *unused):
        if self.connection.state.name != "connected" or self.connection.error:
            for job in self.jobs.values():
                if job.state in ("queued", "running"):
                    self._fail(job, "Lost the AI Diffusion connection. Check the backend and submit again.")

    def _fail(self, job, message):
        job.state = "failed"
        job.error = message
        self.tasks.pop(job.key, None)
        job.mask = b""

    def _room(self):
        # Keep candidates available for review, with bounded session storage.
        if len(self.jobs) < 16:
            return
        oldest = next((j for j in self.jobs.values() if j.state in ("ready", "failed", "cancelled")), None)
        if not oldest:
            raise ValueError("Sixteen AI jobs are active; wait for a job to finish")
        for item in oldest.candidates:
            Path(item["path"]).unlink(missing_ok=True)
        del self.jobs[oldest.key]

    def refine(self, params):
        status, styles = self._availability()
        if not status["ready"]:
            raise ValueError(f"AI unavailable: {status.get('error') or status['state']}")
        from ai_diffusion import eventloop
        from ai_diffusion.backend import workflow
        from ai_diffusion.backend.api import (ConditioningInput, ControlInput, InpaintMode,
                                              InpaintParams, WorkflowKind)
        from ai_diffusion.backend.resources import ControlMode
        from ai_diffusion.files import FileLibrary
        from ai_diffusion.image import Bounds, Image, Mask

        doc = get_document(params, require_id=True)
        layer = get_node(doc, params["layer"])
        parent = layer.parentNode()
        if not parent or parent.type() != "grouplayer" or layer.type().endswith("mask"):
            raise ValueError("Choose a layer under a group or the document root; a mask cannot receive an AI result")
        _rgba8(doc)
        _rgba8(layer)
        doc.waitForDone()
        doc.refreshProjection()
        doc.waitForDone()
        area, alpha = _mask(doc, layer, params.get("mask", {"type": "layer_alpha"}))
        whole = QRect(0, 0, doc.width(), doc.height())
        region = _rect(params["context_rect"], whole) if "context_rect" in params else whole
        if not region.contains(area):
            raise ValueError("context_rect must contain the entire edit mask")
        context = params.get("context", "canvas")
        if context not in ("layer", "canvas"):
            raise ValueError("context must be canvas or layer")
        protected = 0
        if context == "canvas":
            alpha, protected = _protect_foreground(doc, layer, area, alpha)
        raw = _context_pixels(doc, layer if context == "layer" else None, region)
        if len(raw) != region.width() * region.height() * 4:
            raise ValueError("Krita could not read the requested RGBA refinement context")
        canvas = Image.from_packed_bytes(raw, Bounds(*region.getRect()).extent, channels=4)
        target = Bounds(area.x() - region.x(), area.y() - region.y(), area.width(), area.height())
        mask = Mask(target, QByteArray(alpha))
        prompt = params.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("A descriptive prompt is required")
        client = self.connection.client
        if "style" in params:
            selected = next((s for s in styles if s[0].filename == params["style"]), None)
            if selected is None:
                raise ValueError("Unknown or unavailable style ID; consult ai_status")
        else:
            selected = next((s for s in styles if s[1].supports_edit), styles[0])
        style, arch = selected
        strength = params.get("strength", 1.0 if arch.supports_edit else 0.45)
        if (type(strength) not in (float, int) or not math.isfinite(strength) or not 0 < strength <= 1):
            raise ValueError("strength must be greater than 0 and at most 1")
        count = params.get("candidates", 1)
        seed = params.get("seed", workflow.generate_seed())
        if type(count) is not int or count not in (1, 2, 3):
            raise ValueError("candidates must be 1, 2 or 3")
        if type(seed) is not int or not 0 <= seed <= 0xffffffff:
            raise ValueError("seed must be an unsigned 32-bit integer")
        refs = params.get("references", [])
        if not isinstance(refs, list) or len(refs) > 2:
            raise ValueError("Use up to two reference images")
        if refs and not (arch.supports_edit or client.models.for_arch(arch).ip_adapter.find(ControlMode.reference)):
            raise ValueError("This style has no reference image support; choose a supported edit style")
        controls = [ControlInput(ControlMode.reference, _reference(path)) for path in refs]
        cond = ConditioningInput(prompt, control=controls, edit_reference=arch.supports_edit)
        prepared = workflow.prepare_prompts(cond, style, seed, arch)
        work = workflow.prepare(WorkflowKind.refine_region, canvas, prepared.conditioning, style,
                                seed, client.models, FileLibrary.instance(), client.performance_settings,
                                mask=mask, strength=strength, loras=prepared.loras,
                                inpaint=InpaintParams(InpaintMode.custom, target))
        work.batch_count = 1
        self._room()
        original = (_hash(layer.pixelData(*area.getRect()))
                    if layer.type() == "paintlayer" and not layer.animated() else "")
        job = Job(document_id(doc), node_id(layer), node_id(layer.parentNode()),
                  (doc.width(), doc.height()), doc.colorProfile(), area, alpha, context, region,
                  _hash(raw), _hash(layer.projectionPixelData(*area.getRect())), count, seed,
                  style.filename, protected, original)
        self.jobs[job.key] = job
        self.tasks[job.key] = (client, work)
        eventloop.run(self._enqueue(job))
        return job.info()

    async def _enqueue(self, job):
        if job.key not in self.tasks:
            return
        index = len(job.candidates)
        client, work = self.tasks[job.key]
        seed = (job.seed + index) % (2**32)
        try:
            work = replace(work, sampling=replace(work.sampling, seed=seed))
            work = _candidate_workflow(work, client.models)
            remote_id = await client.enqueue(work, front=False)
            if job.key in self.tasks:
                job.active_id = remote_id
            else:
                await client.cancel([remote_id])
        except Exception as exc:
            if job.state != "cancelled":
                self._fail(job, str(exc))

    def _message(self, message):
        if not message.job_id:
            return
        job = next((j for j in self.jobs.values() if j.active_id == message.job_id and j.key in self.tasks), None)
        if not job:
            return
        try:
            event = message.event.name
            if event == "finished":
                if message.images is None or len(message.images) != 1:
                    raise ValueError("Expected exactly one result image from this candidate")
                self._candidate(job, message.images[0])
            elif event in ("error", "interrupted"):
                self._fail(job, str(message.error or "Backend interrupted this job"))
            elif event == "progress":
                job.state = "running"
                job.progress = (len(job.candidates) + max(0.0, min(1.0, message.progress))) / job.count
        except Exception as exc:
            self._fail(job, str(exc))

    def _candidate(self, job, image):
        area = job.area
        if image.width != area.width() or image.height != area.height():
            raise ValueError("The backend returned a crop of unexpected dimensions")
        rgb = image.to_krita_format()._qimage.convertToFormat(QImage.Format_RGBA8888)
        # Store straight color and soft edit coverage without premultiplication.
        # Even a 1/255 selection must retain the candidate's original RGB.
        pixels = bytearray(rgb.constBits().asstring(rgb.sizeInBytes()))
        pixels[3::4] = job.mask
        qimage = QImage(bytes(pixels), rgb.width(), rgb.height(), rgb.bytesPerLine(), QImage.Format_RGBA8888).copy()
        index = len(job.candidates)
        path = Path(self.outputs.name) / f"{job.key}-{index}.png"
        if not qimage.save(str(path), "PNG"):
            raise OSError("Could not save AI candidate preview")
        job.candidate_hashes.append(_hash(path.read_bytes()))
        job.candidates.append(dict(index=index, path=str(path), seed=(job.seed + index) % (2**32)))
        job.active_id = ""
        job.progress = len(job.candidates) / job.count
        if len(job.candidates) == job.count:
            job.state = "ready"
            job.mask = b""
            self.tasks.pop(job.key, None)
        else:
            from ai_diffusion import eventloop
            job.state = "queued"
            eventloop.run(self._enqueue(job))

    def _job(self, params):
        job = self.jobs.get(params.get("job"))
        if not job:
            raise ValueError("Unknown or expired AI job ID in this Krita session")
        return job

    def job_status(self, params):
        return self._job(params).info()

    def cancel_job(self, params):
        from ai_diffusion import eventloop

        job = self._job(params)
        if job.state in ("queued", "running"):
            client, _ = self.tasks.pop(job.key)
            job.state = "cancelled"
            job.mask = b""
            if job.active_id:
                async def cancel_owned():
                    try:
                        await client.cancel([job.active_id])
                        # Newer ComfyUI can also stop the GPU work for this
                        # exact ID. Older servers return 404 on this endpoint.
                        await client._post(f"api/jobs/{job.active_id}/cancel", {})
                    except Exception as exc:
                        job.error = f"Result discarded; backend stop was not confirmed: {exc}"
                eventloop.run(cancel_owned())
        return job.info()

    def apply_result(self, params):
        job = self._job(params)
        doc = get_document(params, require_id=True)
        if document_id(doc) != job.document or job.state != "ready":
            raise ValueError("Select the original document and wait for the job to be ready")
        index = params.get("candidate", 0)
        if type(index) is not int or index < 0 or index >= len(job.candidates):
            raise ValueError("Invalid candidate index")
        target = params.get("target", "new_layer")
        if target not in ("new_layer", "layer"):
            raise ValueError("target must be new_layer or layer")
        if target == "layer" and "name" in params:
            raise ValueError("name is only used when creating a new layer")
        if target == "new_layer" and index in job.applied:
            result = job.applied[index]
            if doc.nodeByUniqueID(QUuid(result["layer"])) is not None:
                return result
            # The user may have undone or removed the previous result layer.
            # Reuse this candidate after the normal source/context checks below.
            del job.applied[index]
        layer = get_node(doc, job.layer)
        doc.waitForDone()
        doc.refreshProjection()
        doc.waitForDone()
        if ((doc.width(), doc.height()) != job.size or doc.colorProfile() != job.profile
                or not layer.parentNode() or node_id(layer.parentNode()) != job.parent):
            raise ValueError("The canvas or target parent changed; submit a fresh refinement")
        _rgba8(doc)
        _rgba8(layer)
        if _hash(layer.projectionPixelData(*job.area.getRect())) != job.layer_hash:
            raise ValueError("Target pixels changed; submit a fresh refinement")
        if target == "layer" and (not job.original_pixels or
                _hash(layer.pixelData(*job.area.getRect())) != job.original_pixels):
            raise ValueError("Original paint pixels changed or the target has no static paint pixels")
        raw = _context_pixels(doc, layer if job.context == "layer" else None, job.context_rect)
        if _hash(raw) != job.context_hash:
            raise ValueError("Reference context changed; submit a fresh refinement")
        encoded = Path(job.candidates[index]["path"]).read_bytes()
        if _hash(encoded) != job.candidate_hashes[index]:
            raise ValueError("The temporary candidate PNG changed; submit a fresh refinement")
        candidate = QImage.fromData(encoded, "PNG").convertToFormat(QImage.Format_ARGB32)
        if candidate.isNull() or candidate.size() != job.area.size():
            raise ValueError("Candidate preview file is missing or unreadable")
        packed = candidate.constBits().asstring(candidate.sizeInBytes())
        if target == "layer":
            # The PNG's alpha stores edit strength. It describes neither the
            # source material's alpha nor a newly generated transparent cutout.
            if layer.childNodes() or layer.layerStyleToAsl():
                raise ValueError("Use a new layer for an AI target with child masks or layer styles")
            from .canvas_regions import write_pixels
            return write_pixels(self.canvas, doc, layer, job.area, packed, packed[3::4], "preserve")
        name = params.get("name", f"{layer.name()} · AI {index + 1}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Result layer name must be nonempty")
        result = self.canvas.add_image(doc, layer, name, job.area.getRect(), packed)
        job.applied[index] = result
        return result
