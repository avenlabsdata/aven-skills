"""Build a small delivery in the invented scene-capture format that scene_capture_spec.json describes."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

T0 = 1794830400000000000
FRAMES = 180


def sha(path):
    """Hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entry(scene, rel, **extra):
    """Index entry for a file relative to the scene folder."""
    path = scene / rel
    return {"path": rel, "size_bytes": path.stat().st_size, "sha256": sha(path), **extra}


def video(out, size):
    """Six-second H.264 test clip."""
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d=6:s={size}:r=30", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-g", "30", str(out)]
    subprocess.run(cmd, check=True)


def build_scene(root, i):
    """One scene folder; returns its catalog row."""
    scene = root / f"scenes/scene-{i:04d}"
    for sub in ("cams", "meta"):
        (scene / sub).mkdir(parents=True)
    video(scene / "cams/front.mp4", "1280x720")
    video(scene / "cams/side.mp4", "640x480")
    ts = pa.array([T0 + k * 33333333 for k in range(FRAMES)], pa.int64())
    pq.write_table(pa.table({"timestamp_ns": ts, "x": [0.5] * FRAMES}), scene / "tracks.parquet")
    info = {"task": "Sort the parts tray", "outcome": "success", "operator": "op-07", "site": "lab-a"}
    (scene / "meta/info.json").write_text(json.dumps(info))

    def cam(cid, role, primary, rel, w, h):
        return entry(scene, rel, camera_id=cid, role=role, is_primary=primary, width=w, height=h, fps=30, duration_s=6, codec="h264")

    doc = {
        "scene_id": f"scene-{i:04d}",
        "duration_s": 6,
        "clock": {"domain": "utc", "unit": "ns", "start_ns": T0},
        "cameras": [cam("front", "front", True, "cams/front.mp4", 1280, 720), cam("side", "side", False, "cams/side.mp4", 640, 480)],
        "files": [entry(scene, "tracks.parquet", role="tracks", row_count=FRAMES)],
        "info": entry(scene, "meta/info.json"),
    }
    (scene / "scene.json").write_text(json.dumps(doc, indent=1))
    rel = f"scenes/scene-{i:04d}/scene.json"
    return {"scene_id": doc["scene_id"], "scene_path": rel, "scene_sha256": sha(scene / "scene.json"),
            "scene_size_bytes": (scene / "scene.json").stat().st_size, "duration_s": 6.0, "camera_count": 2}


def main():
    """Write the fixture into the folder given on the command line."""
    root = Path(sys.argv[1])
    root.mkdir(parents=True)
    rows = [build_scene(root, i) for i in (1, 2)]
    schema = pa.schema([("scene_id", pa.string()), ("scene_path", pa.string()), ("scene_sha256", pa.string()),
                        ("scene_size_bytes", pa.int64()), ("duration_s", pa.float64()), ("camera_count", pa.int32())])
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), root / "catalog.parquet")
    envelope = {"format_version": "1.0.0", "dataset_id": "scene-test", "created_at": "2026-12-02T12:00:00Z", "scene_count": 2,
                "manifest": {"path": "catalog.parquet", "sha256": sha(root / "catalog.parquet")}}
    (root / "delivery.json").write_text(json.dumps(envelope, indent=1))
    readme = "Two capture scenes in the scene format: delivery.json, catalog.parquet and one folder per scene. "
    (root / "README.md").write_text("# Scene test delivery\n\n" + readme * 4 + "\n")


if __name__ == "__main__":
    main()
