"""Small shared driver for the examples. All drawing happens in Krita."""
import argparse
import json
from pathlib import Path
from runpy import run_path
from uuid import uuid4


CLIENT = Path(__file__).resolve().parents[1] / "skill" / "krita-agent-bridge" / "scripts" / "client.py"


class Drawing:
    def __init__(self, client, session):
        self.client = client
        self.send = run_path(str(client))["call"]
        self.session = session
        self.session = self.request("status")["session"]

    def request(self, method, **params):
        try:
            reply = self.send(method, params, str(uuid4()), timeout=60, session=self.session)
        except (ValueError, OSError) as error:
            raise RuntimeError(f"{method}: {error}") from error
        if not reply["ok"]:
            error = reply["error"]
            raise RuntimeError(f"{method} ({error['code']}): {error['message']}")
        return reply["result"]

    def create(self, name, width, height):
        info = self.request("create_document", name=name, width=width, height=height,
                            profile="sRGB-elle-V2-srgbtrc.icc", show=True)
        self.document = info["document"]
        # Hide only the new document's default background, including for transparent stickers.
        for node in self.edit("list_layers")["layers"]:
            if node["type"] == "paintlayer":
                self.edit("update_layer", layer=node["layer"], visible=False)

    def edit(self, method, **params):
        return self.request(method, document=self.document, **params)

    def layer(self, name, **params):
        self.target = self.edit("create_layer", name=name, **params)["layer"]
        return self.target

    def ellipse(self, color, x, y, width, height, opacity=1):
        self.edit("fill_shape", layer=self.target, shape="ellipse", color=color,
                  rect=[x, y, width, height], opacity=opacity)

    def rect(self, color, x, y, width, height):
        self.edit("fill_shape", layer=self.target, shape="rectangle", color=color, rect=[x, y, width, height])

    def polygon(self, color, points):
        self.edit("fill_shape", layer=self.target, shape="polygon", color=color, points=points)


def run(draw, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--output", type=Path, required=True, help="New PNG path in an existing directory")
    parser.add_argument("--session", help="Session ID if several Krita instances are open")
    parser.add_argument("--client", type=Path, default=CLIENT, help="Path to the Skill's scripts/client.py")
    args = parser.parse_args()
    output = args.output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        parser.error(f"Output exists, choose a new filename: {output}")
    if output.suffix.lower() != ".png" or not output.parent.is_dir():
        parser.error("Use a .png path in an existing directory")
    try:
        art = Drawing(args.client.expanduser().resolve(), args.session)
        draw(art)
        result = art.edit("export_png", path=str(output))
        print(json.dumps(dict(ok=True, session=art.session, document=art.document, **result)))
    except (ValueError, RuntimeError, OSError, ImportError) as error:
        parser.exit(1, f"{error}\n")
