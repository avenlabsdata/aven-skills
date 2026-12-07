"""Self-test for the delivery checks: local fixtures only, no bucket access needed (the partner list is a file).

    python3 tests/run_tests.py          # use a python with pyarrow to include the spec cases

Builds a broken and a clean standard delivery, a conforming and a broken customer-format delivery, runs the checker on
each and asserts on the findings. Atlas is never read: the partner list and the source maps are files. The config
folder is a throwaway one with invented names; the private config is never read.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / "plugins/delivery/skills/stage-delivery"
CHECK = [sys.executable, str(ROOT / "scripts/check_delivery.py")]
fails = []


def ffmpeg(out, size="160x120", dur=1, extra=()):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=d={dur}:s={size}:r=30", "-pix_fmt", "yuv420p", *extra, str(out)], check=True)


CONFIG_DIR = Path(tempfile.mkdtemp())
(CONFIG_DIR / "config.json").write_text(json.dumps({
    "delivery_bucket": "example-deliveries", "state_prefix": "_delivery_receipts", "manifest_uri": "s3://example-internal/manifests",
    "read_dsn_file": "/nonexistent", "writer_dsn_file": "/nonexistent", "internal_email_domains": ["example.com"],
    "internal_ref_patterns": ["s3://example-(?!deliveries\\b)[a-z0-9-]+"]}))
# no Atlas, no cache or private config from this machine
OFFLINE = dict(os.environ, DELIVERY_DB_DSN_FILE="/nonexistent", HOME=tempfile.mkdtemp(), STAGE_DELIVERY_CONFIG_DIR=str(CONFIG_DIR))
os.environ.update(OFFLINE)  # every script call, make_manifest.py included, sees only the throwaway config


def check(name, target, dest, kind, *more, sources="default"):
    src = [] if sources is None else ["--sources", str(SOURCES if sources == "default" else sources)]
    r = subprocess.run(CHECK + [str(target), "--dest", dest, "--customer", dest.split("/")[3], "--kind", kind, "--partners-file", str(HERE / "partners.txt"), *src, *more],
                       capture_output=True, text=True, env=OFFLINE)
    return r.returncode, r.stdout + r.stderr


def expect(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name + (": " + detail[-600:] if detail else ""))


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    (HERE / "partners.txt").write_text("Quillmarsh\nTamber Studios\nZQX\nAmple\n")
    dest = "s3://example-deliveries/acme/samples/ego_clips/2026-12-02/"
    SOURCES = tmp / "sources.csv"  # outside every delivery folder
    SOURCES.write_text("path,source,partner\npartner_1/,s3://example-raw/tamber/batch1/,Tamber Studios\n*,generated,\n")

    # 1. broken standard delivery
    bad = tmp / "bad"
    (bad / "partner_1").mkdir(parents=True)
    (bad / "Quillmarsh").mkdir()
    ffmpeg(bad / "partner_1/a.mp4", extra=["-metadata", "location=+37.7749-122.4194/"])
    ffmpeg(bad / "partner_1/b.mp4")
    shutil.copy(bad / "partner_1/b.mp4", bad / "Quillmarsh/c.mp4")
    (bad / "partner_1/empty.json").write_text("")
    (bad / ".DS_Store").write_text("")
    (bad / "MANIFEST_internal.csv").write_text("x\n")
    (bad / "sensors").mkdir()
    (bad / "sensors/internal_imu.json").write_text('{"note": "an ample supply of parts"}')
    ffmpeg(bad / "partner_1/whole.mp4", dur=6, extra=["-movflags", "+faststart"])
    data = (bad / "partner_1/whole.mp4").read_bytes()
    (bad / "partner_1/cut_end.mp4").write_bytes(data[: len(data) * 6 // 10])   # index at the front, data cut off
    (bad / "partner_1/cut_index.mp4").write_bytes((bad / "partner_1/b.mp4").read_bytes()[:-400])  # index at the end, lost
    (bad / "partner_1/meta.json").write_text('{"episode": 1, "frames": [1, 2,')
    (bad / "partner_1/table.parquet").write_bytes(b"PAR1" + b"\x00" * 400)
    (bad / "README.md").write_text("# Sample\nClips from Tamber Studios, sourced at s3://example-partner-registry/x. Ask ops@example.com. The ZQX of the story.\n")
    subprocess.run([sys.executable, str(ROOT / "scripts/make_manifest.py"), str(bad), "--out", str(bad / "MANIFEST.csv")], check=True, capture_output=True)
    with open(bad / "MANIFEST.csv", "a") as f:
        f.write("partner_1/gone.mp4,12\n")
    code, out = check("bad", bad, dest, "sample")
    expect("broken delivery fails", code == 1, out)
    for needle in ["zero-byte files", "junk or temporary", "files look internal", "manifest rows have no object", "partner name in a file path: `Quillmarsh`",
                   "partner name: `Tamber Studios`", "internal reference: `s3://example-partner-registry`", "internal email", "location tag in a video container",
                   "[REVIEW] partner names: short partner name: `ZQX`"]:
        expect(f"  finds: {needle}", needle in out, out)
    for needle in ["1 files: is cut off or damaged", "partner_1/cut_end.mp4", "1 files: cannot be opened", "partner_1/cut_index.mp4", "1 files: is not valid JSON",
                   "1 files: .parquet file has no end marker", "1 files are byte-identical copies of another file", "Quillmarsh/c.mp4 = partner_1/b.mp4"]:
        expect(f"  finds: {needle}", needle in out, out)
    expect("  a whole clip is not reported", "whole.mp4" not in out, out)
    expect("  'ample' in prose is not a partner hit", "`ample`" not in out and "`Ample`" not in out, out)
    code, out = check("bad-allow", bad, dest, "sample", "--allow-file", "sensors/internal_imu.json")
    expect("--allow-file exempts a legitimate name", "2 files look internal" not in out and "1 files look internal" in out, out)
    code, out = check("bad-quick", bad, dest, "sample", "--quick")
    expect("--quick still finds listing problems, reads no content", "junk or temporary" in out and "Tamber Studios" not in out and "Quick run" in out, out)
    expect("--quick opens no clip but still finds identical files", "cut off" not in out and "byte-identical" in out, out)

    # 2. clean standard delivery
    ok = tmp / "ok"
    (ok / "partner_1").mkdir(parents=True)
    ffmpeg(ok / "partner_1/a.mp4")
    ffmpeg(ok / "partner_1/b.mp4", size="320x240")
    (ok / "README.md").write_text("# Sample\n" + "Two egocentric clips from one partner, H.264 in MP4, listed in MANIFEST.csv with sizes and checksums. " * 4)
    subprocess.run([sys.executable, str(ROOT / "scripts/make_manifest.py"), str(ok), "--sha256", "--out", str(ok / "MANIFEST.csv")], check=True, capture_output=True)
    code, out = check("ok", ok, dest, "sample")
    expect("clean delivery passes; the only note is that Atlas was not read", code == 0 and "PASSED, 1 to review" in out and "asset ids were not looked up" in out, out)
    expect("clean delivery: both clips opened, none failed", "integrity: 2 clips opened, start decoded and end read; 1 other files checked; 0 failed" in out, out)
    code, out = check("ok-full", ok, dest, "sample", "--full-decode")
    expect("--full-decode passes on the clean delivery", code == 0 and "decoded end to end" in out, out)
    code, out = check("ok-layout", ok, "s3://example-deliveries/acme/ego_clips/2026-12-02/", "sample")
    expect("wrong path layout blocks", code == 1 and "does not match the layout" in out, out)
    code, out = check("ok-nospec", ok, dest, "sample")
    expect("no spec is applied unless named", "requirements" not in out, out)
    expect("source map: files, generated and partner counts reported", "sources: 4 files, 2 generated, 1 partners" in out, out)

    # 2b. source map
    code, out = check("ok-nomap", ok, dest, "sample", sources=None)
    expect("no source map blocks (samples too)", code == 1 and "no source map" in out, out)
    m = tmp / "m1.csv"
    m.write_text("path,source,partner\npartner_1/a.mp4,s3://example-raw/tamber/batch1/a.mp4,Tamber Studios\nvideos/,s3://example-raw/x/,ZQX\n")
    code, out = check("ok-uncovered", ok, dest, "sample", sources=m)
    expect("a file the map does not cover blocks", code == 1 and "1 files are not covered by the source map" in out and "partner_1/b.mp4" in out, out)
    expect("a map row that matches nothing is reported", "1 rows of the source map match no file" in out, out)
    m.write_text("path,source,partner\npartner_1/,s3://example-raw/tamber/batch1/,Tamber Studios Inc\n")
    code, out = check("ok-unknown", ok, dest, "sample", sources=m)
    expect("a partner that is not an Atlas name blocks", code == 1 and "not an Atlas partner name" in out, out)
    m.write_text("path,source\npartner_1/,s3://example-raw/tamber/batch1/\n")
    code, out = check("ok-nopartner", ok, dest, "sample", sources=m)
    expect("a source with no known partner blocks", code == 1 and "no known partner" in out, out)
    m.write_text("path,source,partner\npartner_1/,s3://example-deliveries/acme/old/,ZQX\n")
    code, out = check("ok-selfsource", ok, dest, "sample", sources=m)
    expect("the delivery bucket is not a source", code == 1 and "the source is the delivery bucket itself" in out, out)
    shutil.copy(SOURCES, ok / "sources.csv")
    code, out = check("ok-inside", ok, dest, "sample", sources=ok / "sources.csv")
    expect("a source map inside the delivery blocks", code == 1 and "inside the delivery folder" in out, out)
    (ok / "sources.csv").unlink()

    # 3. Requirements spec engine, on an invented scene-capture format (needs pyarrow)
    try:
        import pyarrow  # noqa: F401
        have_arrow = True
    except ImportError:
        have_arrow = False
        print("skip spec cases (no pyarrow in this python)")
    if have_arrow:
        spec = str(HERE / "fixtures/scene_capture_spec.json")
        sdest = "s3://example-deliveries/acme/deliveries/scene_test/2026-12-02/"
        good = tmp / "scene_ok"
        subprocess.run([sys.executable, str(HERE / "fixtures/make_scene_fixture.py"), str(good)], check=True)
        subprocess.run([sys.executable, str(ROOT / "scripts/make_manifest.py"), str(good), "--out", str(good / "MANIFEST.csv")], check=True, capture_output=True)
        code, out = check("scene-ok", good, sdest, "delivery", "--spec", spec)
        expect("conforming scene delivery passes the spec", code == 0 and "16 rules, 0 failed, 0 not checked" in out, out)
        broken = tmp / "scene_bad"
        shutil.copytree(good, broken)
        s1, s2 = broken / "scenes/scene-0001", broken / "scenes/scene-0002"
        d = json.loads((broken / "delivery.json").read_text())
        d["format_version"] = "<approved-version>"
        (broken / "delivery.json").write_text(json.dumps(d))
        j = json.loads((s1 / "scene.json").read_text())
        j["cameras"][1]["is_primary"] = True
        j["clock"]["domain"] = "relative"
        j["cameras"][0]["sha256"] = "0" * 64
        j["cameras"][0]["width"] = 1920
        (s1 / "scene.json").write_text(json.dumps(j))
        (s1 / "notes.txt").write_text("left over")
        ffmpeg(s2 / "cams/side.mp4", size="320x240", dur=3)
        info = json.loads((s2 / "meta/info.json").read_text())
        info.pop("outcome")
        (s2 / "meta/info.json").write_text(json.dumps(info))
        code, out = check("scene-bad", broken, sdest, "delivery", "--spec", spec)
        expect("broken scene delivery fails the spec", code == 1, out)
        for needle in ["placeholder or empty values", "clock.domain='relative'", "is true 2 times", "does not list notes.txt", "declared sha256 000000000000",
                       "declared width 1920, file 1280", "missing outcome", "manifest sha256"]:
            expect(f"  finds: {needle}", needle in out, out)

    (HERE / "partners.txt").unlink()

print(f"\n{len(fails)} failed" if fails else "\nall passed")
for f in fails:
    print(" -", f)
sys.exit(1 if fails else 0)
