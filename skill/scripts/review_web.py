"""Serve a local schematic review from a lceda-wish generation report."""

import argparse
import base64
from copy import deepcopy
import functools
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

SCRIPTS = Path(__file__).resolve().parent
ASSET_DIR = SCRIPTS.parent / "assets" / "review-web"
from gen import result_nets
from revise_inplace import digest, sch_file


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def on_segment(point, segment):
    x, y = point
    x1, y1, x2, y2 = segment
    return (y == y1 == y2 and min(x1, x2) <= x <= max(x1, x2)) or (
        x == x1 == x2 and min(y1, y2) <= y <= max(y1, y2)
    )


def split_at_junctions(segments):
    """Keep a segment end at every junction used by another segment in this group."""
    vertices = {tuple(w["line"][i:i + 2]) for w in segments for i in (0, 2)}
    distinct = {}
    for wire in segments:
        points = sorted(point for point in vertices if on_segment(point, wire["line"]))
        for start, end in zip(points, points[1:]):
            distinct[(start, end)] = {**wire, "line": [*start, *end]}
    return list(distinct.values())


class Review:
    def __init__(self, design_path, report_path, project):
        design = load_json(design_path)
        report = load_json(report_path)
        if not report.get("passed"):
            raise ValueError("請載入通過驗收的生成報告。")
        result = report["result"]
        nets = result_nets(result)
        expected = {}
        for wire in design["wires"]:
            expected.setdefault(wire["net"], set()).update(wire["pins"])
        if expected != {name: {f"{d}.{p}" for d, p in pins} for name, pins in nets.items()}:
            raise ValueError("需求單與報告的網路接腳不一致。")

        self.image = base64.b64decode(result["renderB64"], validate=True)
        if not self.image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("報告須包含嘉立創 EDA 的 PNG 預覽。")
        self.region = result["render"]["region"]
        self.previous_image = self.image
        self.lock = threading.Lock()
        self.project = project.resolve() if project else None
        self.source = None
        self.source_hash = None
        if self.project:
            source_path = sch_file(str(self.project))
            if not self.project.is_file() or not source_path:
                raise ValueError("找不到指定的嘉立創 EDA 工程或圖頁。")
            self.source = Path(source_path).resolve()
            reported = Path(result["formatValidation"]["input"]["path"]).resolve()
            pages = list((self.project.parent / "sch").rglob("*.esch2"))
            if self.source != reported or len(pages) != 1:
                raise ValueError("寫回需要報告所對應的單頁工程。")
            if self.source.stat().st_mtime_ns > report_path.stat().st_mtime_ns:
                raise ValueError("圖頁已有更新，請用最新的驗收報告開啟寫回模式。")
            self.source_hash = digest(self.source)

        self.pins = result.get("pinMap") or {}
        self.netlist = {name: sorted(f"{d}-{p}" for d, p in pins) for name, pins in nets.items()}
        self.connections = {name: [f"{d}.{p}" for d, p in pins] for name, pins in nets.items()}
        self.components = result["components"]
        wire_groups = {}
        self.wire_anchors = {}
        for wire in result["wires"]:
            points = wire["line"]
            if wire.get("pin") and len(points) == 4:
                self.wire_anchors[wire["primitiveId"]] = [(points[i] + points[i + 2]) / 2 for i in (0, 1)]
            for i in range(0, len(points) - 2, 2):
                wire_groups.setdefault(wire["primitiveId"], []).append(
                    {"net": wire["net"], "id": wire["primitiveId"], "line": points[i:i + 4]}
                )
        self.segments = [segment for group in wire_groups.values() for segment in split_at_junctions(group)]

        self.labels = []
        self.hidden_wires = set()
        for wire in design["wires"]:
            placement = wire.get("routeLabel")
            point = placement
            if placement is False and wire.get("routes"):
                point = wire["routes"][0][0]
                if isinstance(point, str):
                    pin = self.pins.get(point)
                    point = [pin["x"], pin["y"]] if pin else None
            if not isinstance(point, list):
                continue
            candidates = [segment for segment in self.segments
                          if segment["net"] == wire["net"] and on_segment(point, segment["line"])]
            ids = {segment["id"] for segment in candidates}
            if len(ids) == 1:
                wire_id = ids.pop()
                if placement is False:
                    self.hidden_wires.add(wire_id)
                else:
                    self.labels.append({"net": wire["net"], "point": point.copy(), "wire": wire_id})
                    self.wire_anchors[wire_id] = point.copy()

        self.blocks = design.get("schematicBlocks") or [{
            "title": "全頁原理圖",
            "note": "",
            "bounds": [self.region[key] for key in ("minX", "minY", "maxX", "maxY")],
            "components": [part["designator"] for part in self.components],
        }]
        self.title = design["title"]
        self.page = result.get("pageName", "")
        reported_path = result.get("formatValidation", {}).get("input", {}).get("path")
        self.project_name = self.title
        if reported_path:
            self.project_name = Path(reported_path).parents[2].name
        if self.project:
            self.project_name = self.project.stem
        self.change = None
        self.revision = 0
        self.undo_change = None

    def component_route(self, part):
        terminals = [(ref, [pin["x"], pin["y"]]) for ref, pin in self.pins.items()
                     if ref.startswith(part["designator"] + ".")]
        if len(terminals) != 2:
            return None
        (_, first), (_, second) = terminals
        axis = 0 if first[1] == second[1] else 1
        if first[axis] == second[axis] or first[1 - axis] != second[1 - axis]:
            return None

        attached = []
        limits = []
        terminals.sort(key=lambda terminal: terminal[1][axis])
        for (ref, point), side in zip(terminals, (-1, 1)):
            pin_nets = {name for name, members in self.connections.items() if ref in members}
            on_pin = [segment for segment in self.segments if on_segment(point, segment["line"])]
            if len(on_pin) != 1 or {on_pin[0]["net"]} != pin_nets:
                return None
            wire = on_pin[0]
            if attached and attached[0][3]["id"] == wire["id"]:
                return None
            ends = [wire["line"][:2], wire["line"][2:]]
            if point not in ends:
                return None
            other = ends[1 - ends.index(point)]
            if other[1 - axis] != point[1 - axis] or (other[axis] - point[axis]) * side <= 0:
                return None
            center = part[("x", "y")[axis]]
            anchor = self.wire_anchors.get(wire["id"])
            stop = anchor if anchor and on_segment(anchor, wire["line"]) else other
            limits.append(center + stop[axis] - point[axis] - 5 * side)
            attached.append((ref, point, other, wire))
        return axis, limits, attached

    def propose_component(self, designator, point):
        part = next((item for item in self.components if item["designator"] == designator), None)
        route = self.component_route(part) if part else None
        if route is None:
            raise ValueError("請選擇兩端各接一條同軸直線的雙腳元件。")
        axis, (lower, upper), attached = route
        before = [part["x"], part["y"]]
        if (point == before or point[1 - axis] != before[1 - axis]
                or (point[axis] - before[axis]) % 5 or not lower <= point[axis] <= upper):
            raise ValueError(f"請沿原導線以 5 為步進，位置須在 {lower:g} 至 {upper:g} 之間。")
        changes = []
        for ref, original, fixed, wire in attached:
            moved = original.copy()
            moved[axis] += point[axis] - before[axis]
            line = moved + fixed
            for existing in self.segments:
                if existing is wire:
                    continue
                other = existing["line"]
                if all(max(min(original[i], moved[i]), min(other[i], other[i + 2]))
                       <= min(max(original[i], moved[i]), max(other[i], other[i + 2])) for i in (0, 1)):
                    raise ValueError("位移範圍碰到另一條導線。")
            if any(label["wire"] == wire["id"] and on_segment(label["point"], wire["line"])
                   and not on_segment(label["point"], line) for label in self.labels):
                raise ValueError("位移會讓現有網標離開導線，請縮短移動距離。")
            changes.append({"id": wire["id"], "net": wire["net"], "pin": ref,
                            "position": moved, "before": wire["line"], "after": line})
        return {"part": designator, "before": before, "after": point, "wires": changes}

    def state(self):
        movable = {}
        for part in self.components:
            route = self.component_route(part)
            if route is not None:
                axis, limits, _ = route
                movable[part["designator"]] = {"axis": axis, "limits": limits}
        return {
            "title": self.title, "page": self.page, "project": self.project_name,
            "blocks": self.blocks, "components": self.components, "pins": self.pins,
            "nets": self.connections, "segments": self.segments, "labels": self.labels, "movable": movable,
            "region": self.region, "writeEnabled": bool(self.project),
            "revision": self.revision, "change": self.change,
            "undoAvailable": bool(self.project and self.undo_change),
        }

    def propose(self, request):
        if request.get("revision") != self.revision:
            raise ValueError("畫面版本已更新，請重新整理後再試。")
        label_id = request.get("label")
        point = request.get("point")
        if not isinstance(point, list) or len(point) != 2 or any(type(v) is not int for v in point):
            raise ValueError("請在原導線上選擇整數座標。")
        if "part" in request:
            return self.propose_component(request["part"], point)
        if type(label_id) is not int or not 0 <= label_id < len(self.labels):
            raise ValueError("請選擇一個網標。")
        label = self.labels[label_id]
        before = label["point"]
        if point == before:
            raise ValueError("請選擇新的網標位置。")
        matches = [s for s in self.segments if on_segment(point, s["line"])]
        if not matches or {s["id"] for s in matches} != {label["wire"]}:
            raise ValueError("新位置須位於原導線上，並避開其他導線的交叉點。")
        if any(p["x"] == point[0] and p["y"] == point[1] for p in self.pins.values()):
            raise ValueError("請在導線上選擇離接腳有空間的位置。")
        if any(other["point"] == point for other in self.labels):
            raise ValueError("該位置已有網標。")
        return {"label": label_id, "net": label["net"], "before": before.copy(), "after": point}

    def apply(self, request):
        if not self.project:
            raise ValueError("此工作台以審查模式開啟。")
        change = self.propose(request)
        drawing = deepcopy({
            "components": self.components, "pins": self.pins, "segments": self.segments,
            "labels": self.labels, "wire_anchors": self.wire_anchors,
            "hidden_wires": sorted(self.hidden_wires),
        })
        backup = self._commit_change(change)
        self.undo_change = {"backup": backup, "currentDigest": self.source_hash, "drawing": drawing}
        return self.state()

    def undo(self, request):
        if not self.project:
            raise ValueError("此工作台以審查模式開啟。")
        if request.get("revision") != self.revision:
            raise ValueError("畫面版本已更新，請重新整理後再試。")
        if self.undo_change is None:
            raise ValueError("目前沒有可撤銷的修改。")
        if self.undo_change["currentDigest"] != self.source_hash:
            raise ValueError("工程在其他地方被更新。請用最新報告重新開啟。")
        drawing = self.undo_change["drawing"]
        _, image = self._run_revision({"restoreBackup": self.undo_change["backup"]}, drawing["hidden_wires"])
        self.components = drawing["components"]
        self.pins = drawing["pins"]
        self.segments = drawing["segments"]
        self.labels = drawing["labels"]
        self.wire_anchors = drawing["wire_anchors"]
        self.hidden_wires = set(drawing["hidden_wires"])
        change = {**self.change, "before": self.change["after"], "after": self.change["before"], "undone": True}
        if "wires" in change:
            change["wires"] = [
                {**wire, "before": wire["after"], "after": wire["before"],
                 "position": [self.pins[wire["pin"]][axis] for axis in ("x", "y")]}
                for wire in change["wires"]
            ]
        self._record_change(change, image or self.previous_image)
        self.undo_change = None
        return self.state()

    def _commit_change(self, change):
        x, y = change["after"]
        if "part" in change:
            ops = [{"op": "move", "designator": change["part"], "x": x, "y": y}]
            for wire in change["wires"]:
                op = {"op": "resize_wire", "primitiveId": wire["id"], "net": wire["net"],
                      "from": wire["before"], "line": wire["after"],
                      "hiddenLabel": wire["id"] in self.hidden_wires}
                paths = [segment["line"] for segment in self.segments if segment["id"] == wire["id"]]
                if len(paths) > 1:
                    op["groupBefore"] = paths
                    op["groupAfter"] = [wire["after"] if path == wire["before"] else path for path in paths]
                ops.append(op)
        else:
            ops = [{"op": "move_label", "net": change["net"], "from": change["before"],
                    "x": x, "y": y, "strict": True, "wireId": self.labels[change["label"]]["wire"]}]
        report, image = self._run_revision({"ops": ops}, sorted(self.hidden_wires))
        if "part" in change:
            part = next(part for part in self.components if part["designator"] == change["part"])
            part.update(x=x, y=y)
            replacements = {record["detail"]["primitiveId"]: record["detail"]["resultId"]
                            for record in report["opResults"] if record["op"] == "resize_wire"}
            for resized in change["wires"]:
                old_id = resized["id"]
                new_id = replacements[old_id]
                for segment in self.segments:
                    if segment["id"] != old_id:
                        continue
                    if segment["line"] == resized["before"]:
                        segment["line"] = resized["after"]
                    segment["id"] = new_id
                if old_id in self.hidden_wires:
                    self.hidden_wires.remove(old_id)
                    self.hidden_wires.add(new_id)
                if old_id in self.wire_anchors:
                    self.wire_anchors[new_id] = self.wire_anchors.pop(old_id)
                for label in self.labels:
                    if label["wire"] == old_id:
                        label["wire"] = new_id
                pin_x, pin_y = resized["position"]
                self.pins[resized["pin"]].update(x=pin_x, y=pin_y)
        else:
            label = self.labels[change["label"]]
            label["point"] = change["after"]
            self.wire_anchors[label["wire"]] = change["after"]
        self._record_change(change, image)
        return report["sourceBackup"]

    def _record_change(self, change, image):
        self.revision += 1
        change["saved"] = True
        change["rendered"] = image is not None
        self.previous_image = self.image
        if image is not None:
            self.image = image
        self.change = change

    def _run_revision(self, operation, hidden_wires):
        if digest(self.source) != self.source_hash:
            raise ValueError("工程在其他地方被更新。請用最新報告重新開啟。")
        patch = {
            "note": "本機審查頁微調圖面",
            "expectedSourceDigest": self.source_hash,
            "expectedNetlist": self.netlist,
            "hideLabelWires": hidden_wires,
            **operation,
        }
        bounds = ",".join(str(self.region[k]) for k in ("minX", "minY", "maxX", "maxY"))
        with tempfile.TemporaryDirectory(prefix="lceda-wish-review-") as tmp:
            tmp = Path(tmp)
            (tmp / "patch.json").write_text(json.dumps(patch, ensure_ascii=False), encoding="utf-8")
            command = [
                sys.executable, "-X", "utf8", str(SCRIPTS / "revise_inplace.py"),
                "--project", str(self.project), "--patch", str(tmp / "patch.json"),
                "--zoom", bounds, "--zoom-out", str(tmp / "after.png"), "--timeout", "90",
                "--report", str(tmp / "revision.json"),
            ]
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.returncode:
                raise ValueError("嘉立創 EDA 修改未通過驗收。\n" + (result.stdout or result.stderr)[-1400:])
            self.source_hash = digest(self.source)
            report = tmp / "revision.json"
            image = tmp / "after.png"
            return load_json(report) if report.is_file() else None, image.read_bytes() if image.is_file() else None


def offline_html(review):
    """Embed a read-only snapshot, including both renders, in one HTML file."""
    state = review.state()
    state["writeEnabled"] = False
    state["undoAvailable"] = False
    payload = {
        "state": state,
        "currentImage": "data:image/png;base64," + base64.b64encode(review.image).decode("ascii"),
        "previousImage": "data:image/png;base64," + base64.b64encode(review.previous_image).decode("ascii"),
    }
    # Prevent user-authored notes from closing the JSON script element.
    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = (ASSET_DIR / "index.html").read_text(encoding="utf-8")
    styles = (ASSET_DIR / "style.css").read_text(encoding="utf-8")
    script = (ASSET_DIR / "app.js").read_text(encoding="utf-8")
    template = template.replace('<link rel="stylesheet" href="/style.css">', f"<style>{styles}</style>")
    template = template.replace('<script src="/app.js" defer></script>', "")
    return template.replace(
        "</body>",
        f'<script id="offline-review" type="application/json">{embedded}</script>\n'
        f"<script>{script}</script>\n</body>",
    ).encode("utf-8")


ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, review, **kwargs):
        self.review = review
        super().__init__(*args, **kwargs)

    def send_data(self, body, kind, status=200, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, value, status=200):
        self.send_data(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json", status)

    @property
    def local_host(self):
        return f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if self.headers.get("Host") != self.local_host:
            self.send_json({"error": "請使用本機工作台網址。"}, 403)
            return
        path = self.path.split("?", 1)[0]
        if path in ASSETS:
            name, kind = ASSETS[path]
            self.send_data((ASSET_DIR / name).read_bytes(), kind)
        elif path == "/health":
            self.send_json({"project": self.review.project_name, "writeEnabled": bool(self.review.project)})
        elif path == "/api/state":
            with self.review.lock:
                self.send_json(self.review.state())
        elif path == "/offline.html":
            with self.review.lock:
                document = offline_html(self.review)
            self.send_data(document, "text/html; charset=utf-8", attachment="lceda-wish-review.html")
        elif path in ("/previous.png", "/current.png"):
            with self.review.lock:
                image = self.review.previous_image if path == "/previous.png" else self.review.image
                self.send_data(image, "image/png")
        else:
            self.send_json({"error": "找不到頁面。"}, 404)

    def do_POST(self):
        if (self.headers.get("Host") != self.local_host
                or self.headers.get("Origin") != f"http://{self.local_host}"):
            self.send_json({"error": "請從本機工作台送出。"}, 403)
            return
        operations = {"/api/preview": self.review.propose, "/api/apply": self.review.apply,
                      "/api/undo": self.review.undo}
        operation = operations.get(self.path)
        if operation is None:
            self.send_json({"error": "找不到操作。"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096 or self.headers.get_content_type() != "application/json":
                raise ValueError("操作內容格式有誤。")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError("操作內容格式有誤。")
            with self.review.lock:
                self.send_json(operation(request))
        except (ValueError, OSError) as exc:
            self.send_json({"error": str(exc)}, 400)


def main():
    parser = argparse.ArgumentParser(description="開啟本機原理圖審查頁")
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--project", type=Path, help="啟用對指定 .eprj3 的寫回")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--export-html", type=Path, help="匯出可直接開啟的離線審查 HTML")
    args = parser.parse_args()
    try:
        review = Review(args.design, args.report, args.project)
        if args.export_html:
            args.export_html.parent.mkdir(parents=True, exist_ok=True)
            args.export_html.write_bytes(offline_html(review))
            print(args.export_html)
            return
        with ThreadingHTTPServer(("127.0.0.1", args.port), functools.partial(Handler, review=review)) as server:
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
