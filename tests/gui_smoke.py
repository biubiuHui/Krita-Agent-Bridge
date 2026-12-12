"""Exercise native painting in a running test GUI. The new scratch document stays open."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4


CLIENT = Path(__file__).resolve().parents[1] / "skill/krita-agent-bridge/scripts/client.py"


def check_gui(session, brush):
    from PIL import Image

    def call(method, **params):
        completed = subprocess.run(
            [sys.executable, str(CLIENT), method, "--session", session, "--json", json.dumps(params)],
            capture_output=True, text=True, check=False, timeout=70,
        )
        if completed.returncode:
            raise RuntimeError(f"{method} failed: {completed.stdout or completed.stderr}")
        return json.loads(completed.stdout)["result"]

    if brush not in {item["id"] for item in call("list_resources", type="brush", search=brush)["resources"]}:
        raise ValueError(f"Preset {brush!r} is missing. Use --brush with an installed opaque brush.")

    previous = {item["document"] for item in call("list_documents")["documents"]}
    created = call("create_document", name=f"Bridge GUI test {uuid4().hex[:8]}", width=64, height=64,
                   profile="sRGB-elle-V2-srgbtrc.icc", show=False)
    doc = created["document"]
    if doc in previous:
        raise RuntimeError("Expected a new scratch document.")
    call("activate_document", document=doc)
    assert call("get_document")["document"] == doc, "Activation did not select the scratch document."
    layer = call("create_layer", document=doc, name="Paint and erase")["layer"]
    target = dict(document=doc, layer=layer)
    call("set_active_layer", **target)
    assert call("get_document", document=doc)["active_layer"] == layer

    with tempfile.TemporaryDirectory(prefix="krita-bridge-gui-") as temporary:
        def read(label):
            result = call("read_region", **target, rect=[0, 0, 64, 64], source="pixels",
                          path=str(Path(temporary) / (label + ".png")))
            with Image.open(result["path"]) as image:
                center_alpha = image.convert("RGBA").getpixel((32, 32))[3]
            return result["fingerprint"], center_alpha

        blank, blank_alpha = read("blank")
        assert blank_alpha == 0, "New paint layer did not start transparent."
        stroke = dict(**target, brush=brush, size=10, color="#137cc9", opacity=1)
        call("draw_strokes", **stroke, mode="paint", strokes=[[[12, 32], [52, 32]]])
        painted, ink_alpha = read("painted")
        assert painted != blank and ink_alpha > 0, "Paint stroke did not add coverage."
        erased = call("draw_strokes", **stroke, mode="erase", strokes=[[[32, 12], [32, 52]]])
        erased_hash, erased_alpha = read("erased")
        assert erased_hash != painted and erased_alpha < ink_alpha, "Eraser did not lower coverage."
        call("undo_edit", document=doc, edit=erased["edit"])
        assert read("restored")[0] == painted, "Undo did not restore the entire painted layer."
    print(f"PASS. Scratch document {doc} stays open with the restored stroke.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, epilog="Requires Pillow on the client machine.")
    parser.add_argument("--session", type=UUID, required=True, help="Explicit Krita Agent Bridge test session UUID")
    parser.add_argument("--brush", default="b) Basic-5 Size", help="Installed opaque native paint preset")
    options = parser.parse_args()
    check_gui(str(options.session), options.brush)
