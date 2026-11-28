# ruff: noqa: E501 - the embedded HTML/JavaScript is intentionally kept self-contained.

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image

SUPPORTED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
DATASET_ROOT = Path(__file__).resolve().parents[1] / "tests" / "card_detection_dataset"

ANNOTATOR_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>BulkMint card annotator</title><style>
body{margin:0;background:#10191c;color:#edf8f5;font:14px system-ui}header{display:flex;gap:12px;align-items:center;padding:12px;position:sticky;top:0;background:#172226;z-index:2}button,select{padding:8px 12px;background:#24353a;color:#edf8f5;border:1px solid #587076;border-radius:5px}button{cursor:pointer}.primary{background:#23866a;border-color:#72d9ba}#status{color:#9fb5b8}.wrap{padding:12px;overflow:auto}canvas{display:block;max-width:none;background:#222;cursor:crosshair}.help{margin-left:auto;color:#9fb5b8}
</style></head><body><header><select id="images"></select><button id="save" class="primary">Save annotation</button><button id="clear">Clear boxes</button><span id="status"></span><span class="help">Drag: add · Click: select · Delete: remove</span></header><div class="wrap"><canvas id="canvas"></canvas></div>
<script>
const canvas=document.querySelector('#canvas'),ctx=canvas.getContext('2d'),picker=document.querySelector('#images'),status=document.querySelector('#status');
let image=new Image(), boxes=[], selected=-1, start=null, scale=1, items=[];
const draw=()=>{ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,0,0,canvas.width,canvas.height);ctx.lineWidth=3;boxes.forEach((b,i)=>{ctx.strokeStyle=i===selected?'#ffd166':'#25d7a3';ctx.strokeRect(b.x*scale,b.y*scale,b.width*scale,b.height*scale);ctx.fillStyle=ctx.strokeStyle;ctx.fillRect(b.x*scale,b.y*scale,26,20);ctx.fillStyle='#081311';ctx.fillText(String(i+1),b.x*scale+7,b.y*scale+15)});status.textContent=`${boxes.length} card${boxes.length===1?'':'s'}`};
const load=async()=>{const name=picker.value, item=items.find(x=>x.name===name);image.onload=()=>{scale=Math.min(1,Math.max(0.2,1400/image.naturalWidth));canvas.width=Math.round(image.naturalWidth*scale);canvas.height=Math.round(image.naturalHeight*scale);boxes=item.annotation?.cards||[];selected=-1;draw()};image.src='/images/'+encodeURIComponent(name)};
fetch('/api/images').then(r=>r.json()).then(data=>{items=data;picker.innerHTML=items.map(x=>`<option>${x.name}</option>`).join('');if(items.length)load();else status.textContent='No images in this split'});picker.onchange=load;
const point=e=>{const r=canvas.getBoundingClientRect();return{x:(e.clientX-r.left)/scale,y:(e.clientY-r.top)/scale}};
canvas.onmousedown=e=>{const p=point(e);selected=boxes.findIndex(b=>p.x>=b.x&&p.x<=b.x+b.width&&p.y>=b.y&&p.y<=b.y+b.height);if(selected<0)start=p;draw()};
canvas.onmouseup=e=>{if(!start)return;const p=point(e),x=Math.min(start.x,p.x),y=Math.min(start.y,p.y),width=Math.abs(p.x-start.x),height=Math.abs(p.y-start.y);start=null;if(width>10&&height>10)boxes.push({x:Math.round(x),y:Math.round(y),width:Math.round(width),height:Math.round(height)});draw()};
document.onkeydown=e=>{if((e.key==='Delete'||e.key==='Backspace')&&selected>=0){boxes.splice(selected,1);selected=-1;draw()}};
document.querySelector('#clear').onclick=()=>{if(confirm('Remove every box for this image?')){boxes=[];selected=-1;draw()}};
document.querySelector('#save').onclick=async()=>{const payload={version:1,image:picker.value,image_width:image.naturalWidth,image_height:image.naturalHeight,expected_count:boxes.length,cards:boxes};const r=await fetch('/api/annotations/'+encodeURIComponent(picker.value),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});status.textContent=r.ok?`Saved ${boxes.length} cards`:`Save failed: ${await r.text()}`;if(r.ok){const item=items.find(x=>x.name===picker.value);item.annotation=payload}};
</script></body></html>"""


def annotation_path(split_root: Path, image_name: str) -> Path:
    return split_root / "annotations" / f"{Path(image_name).stem}.json"


def validate_annotation(payload: object, image_path: Path) -> dict[str, object]:
    if not isinstance(payload, dict) or not isinstance(payload.get("cards"), list):
        raise ValueError("Annotation must contain a cards array")
    with Image.open(image_path) as image:
        image_width, image_height = image.size
    cards: list[dict[str, int]] = []
    for raw in payload["cards"]:
        if not isinstance(raw, dict):
            raise ValueError("Each card must be an object")
        box = {key: round(float(raw[key])) for key in ("x", "y", "width", "height")}
        if box["width"] <= 0 or box["height"] <= 0:
            raise ValueError("Card dimensions must be positive")
        if box["x"] < 0 or box["y"] < 0:
            raise ValueError("Card coordinates must be inside the image")
        if box["x"] + box["width"] > image_width or box["y"] + box["height"] > image_height:
            raise ValueError("Card box extends outside the image")
        cards.append(box)
    return {
        "version": 1,
        "image": image_path.name,
        "image_width": image_width,
        "image_height": image_height,
        "expected_count": len(cards),
        "cards": cards,
    }


def build_handler(split_root: Path) -> type[BaseHTTPRequestHandler]:
    image_root = split_root / "images"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/":
                self._send(ANNOTATOR_HTML.encode(), "text/html; charset=utf-8")
                return
            if path == "/api/images":
                items = []
                for image_path in sorted(image_root.iterdir()):
                    if image_path.suffix.lower() not in SUPPORTED_SUFFIXES:
                        continue
                    label_path = annotation_path(split_root, image_path.name)
                    annotation = json.loads(label_path.read_text()) if label_path.exists() else None
                    items.append({"name": image_path.name, "annotation": annotation})
                self._json(items)
                return
            if path.startswith("/images/"):
                image_name = Path(unquote(path.removeprefix("/images/"))).name
                image_path = image_root / image_name
                if image_path.is_file() and image_path.suffix.lower() in SUPPORTED_SUFFIXES:
                    self._send(image_path.read_bytes(), mimetypes.guess_type(image_path.name)[0] or "application/octet-stream")
                    return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if not path.startswith("/api/annotations/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            image_name = Path(unquote(path.removeprefix("/api/annotations/"))).name
            image_path = image_root / image_name
            if not image_path.is_file() or image_path.suffix.lower() not in SUPPORTED_SUFFIXES:
                self.send_error(HTTPStatus.NOT_FOUND, "Image not found")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                annotation = validate_annotation(payload, image_path)
                output = annotation_path(split_root, image_name)
                output.write_text(json.dumps(annotation, indent=2) + "\n")
            except (ValueError, KeyError, json.JSONDecodeError) as error:
                self.send_error(HTTPStatus.BAD_REQUEST, str(error))
                return
            self._json(annotation)

        def _json(self, value: object) -> None:
            self._send(json.dumps(value).encode(), "application/json")

        def _send(self, body: bytes, content_type: str) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw and save card detection labels")
    parser.add_argument("--split", choices=("development", "regression", "holdout"), default="development")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    split_root = DATASET_ROOT / args.split
    server = ThreadingHTTPServer(("127.0.0.1", args.port), build_handler(split_root))
    url = f"http://127.0.0.1:{args.port}"
    print(f"Annotating {split_root}")
    print(f"Open {url} and press Ctrl+C when finished")
    if not args.no_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
