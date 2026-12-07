"""Direct S3 requests (SigV4, standard library only) for the read paths that the `aws` CLI makes slow.

Every `aws` call costs about 0.8 s of process startup, which dominates a check that lists hundreds of folders and
reads a few hundred small files. This module signs requests itself with the credentials the CLI resolves
(`aws configure export-credentials`), so listing, ranged reads and presigned URLs take tens of milliseconds each.
Read-only: nothing here writes to S3. No boto3 (repo rule); callers fall back to the CLI if this fails.
"""
import datetime
import hashlib
import hmac
import json
import os
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

REGION = os.environ.get("AWS_REGION", "us-west-2")
_creds, _lock = None, threading.Lock()
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
SHARD_CHARS = sorted("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz")
WIDE = 900  # a folder with at least this many children on its first page is split into key ranges


def creds():
    global _creds
    with _lock:
        now = datetime.datetime.now(datetime.timezone.utc)
        if _creds is None or (_creds.get("exp") and _creds["exp"] - now < datetime.timedelta(minutes=5)):
            r = subprocess.run(["aws", "configure", "export-credentials", "--format", "process"], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                raise RuntimeError(f"no AWS credentials: {r.stderr.strip()[:200]}")
            d = json.loads(r.stdout)
            exp = d.get("Expiration")
            _creds = {"key": d["AccessKeyId"], "secret": d["SecretAccessKey"], "token": d.get("SessionToken"),
                      "exp": datetime.datetime.fromisoformat(exp.replace("Z", "+00:00")) if exp else None}
        return _creds


def _sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _signing_key(secret, day):
    return _sign(_sign(_sign(_sign(("AWS4" + secret).encode(), day), REGION), "s3"), "aws4_request")


def _q(s):
    return urllib.parse.quote(str(s), safe="-_.~")


def _request(bucket, key, query=None, headers=None):
    c = creds()
    host = f"{bucket}.s3.{REGION}.amazonaws.com"
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    path = "/" + urllib.parse.quote(key, safe="/-_.~")
    qs = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted((query or {}).items()))
    h = {"host": host, "x-amz-content-sha256": "UNSIGNED-PAYLOAD", "x-amz-date": stamp, **{k.lower(): v for k, v in (headers or {}).items()}}
    if c["token"]:
        h["x-amz-security-token"] = c["token"]
    signed = ";".join(sorted(h))
    canonical = "\n".join(["GET", path, qs, "".join(f"{k}:{h[k]}\n" for k in sorted(h)), signed, "UNSIGNED-PAYLOAD"])
    scope = f"{day}/{REGION}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    sig = hmac.new(_signing_key(c["secret"], day), to_sign.encode(), hashlib.sha256).hexdigest()
    h["authorization"] = f"AWS4-HMAC-SHA256 Credential={c['key']}/{scope}, SignedHeaders={signed}, Signature={sig}"
    req = urllib.request.Request(f"https://{host}{path}" + (f"?{qs}" if qs else ""), headers={k: v for k, v in h.items() if k != "host"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (500, 503) and attempt < 3:
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise


def presign(bucket, key, expires=900):
    c = creds()
    host = f"{bucket}.s3.{REGION}.amazonaws.com"
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    scope = f"{day}/{REGION}/s3/aws4_request"
    path = "/" + urllib.parse.quote(key, safe="/-_.~")
    q = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{c['key']}/{scope}", "X-Amz-Date": stamp,
         "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": "host"}
    if c["token"]:
        q["X-Amz-Security-Token"] = c["token"]
    qs = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(q.items()))
    canonical = "\n".join(["GET", path, qs, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    sig = hmac.new(_signing_key(c["secret"], day), to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{path}?{qs}&X-Amz-Signature={sig}"


def get(bucket, key, max_bytes=None):
    """Object bytes (the first `max_bytes` when given), or None when it cannot be read."""
    try:
        return _request(bucket, key, headers={"range": f"bytes=0-{max_bytes - 1}"} if max_bytes else None)
    except urllib.error.HTTPError as e:
        if e.code == 416:  # empty object
            return b""
        return None
    except Exception:
        return None


def tail(bucket, key, n):
    """The last `n` bytes of an object, or None when it cannot be read."""
    try:
        return _request(bucket, key, headers={"range": f"bytes=-{n}"})
    except Exception:
        return None


ETAGS = {}  # key -> ETag of everything listed in this process: the duplicate search reads it, the listing stays 3-tuples


def _page(bucket, prefix, delimiter=None, start_after=None, token=None):
    q = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
    if delimiter:
        q["delimiter"] = delimiter
    if start_after:
        q["start-after"] = start_after
    if token:
        q["continuation-token"] = token
    root = ET.fromstring(_request(bucket, "", q))
    files = [(e.findtext(NS + "Key"), int(e.findtext(NS + "Size")), e.findtext(NS + "LastModified")[:19]) for e in root.iter(NS + "Contents")]
    ETAGS.update((e.findtext(NS + "Key"), (e.findtext(NS + "ETag") or "").strip('"')) for e in root.iter(NS + "Contents"))
    children = [e.findtext(NS + "Prefix") for e in root.iter(NS + "CommonPrefixes")]
    return files, children, root.findtext(NS + "NextContinuationToken") if root.findtext(NS + "IsTruncated") == "true" else None


def _range(bucket, prefix, start_after=None, end=None):
    """Every key under `prefix` in (start_after, end], recursively."""
    out, token = [], None
    while True:
        files, _, token = _page(bucket, prefix, start_after=None if token else start_after, token=token)
        if end is not None:
            kept = [f for f in files if f[0] <= end]
            out += kept
            if len(kept) < len(files):
                return out
        else:
            out += files
        if not token:
            return out


def _common(strings):
    lo, hi = min(strings), max(strings)
    i = 0
    while i < len(lo) and i < len(hi) and lo[i] == hi[i]:
        i += 1
    return lo[:i]


def list_prefix(bucket, prefix, threads=32):
    """[(key, size, modified)] for everything under `prefix`.

    Folders are walked level by level while they are narrow. A wide folder (hundreds of thousands of episode
    directories) is not walked child by child: its keyspace is cut into ranges at <common name prefix><character>
    boundaries and the ranges are listed recursively in parallel. Ranges partition the keyspace, so the result is
    complete whatever the names are.
    """
    out, lock = [], threading.Lock()

    def walk(pfx, depth):
        files, children, token = _page(bucket, pfx, delimiter="/")
        jobs = []
        if token is None and len(children) < WIDE and depth < 6:
            with lock:
                out.extend(files)
            return [(walk, (ch, depth + 1)) for ch in children]
        if len(children) >= WIDE:
            stem = _common(children)
            bounds = [stem + ch for ch in SHARD_CHARS]
            ranges = [(None, bounds[0])] + list(zip(bounds, bounds[1:])) + [(bounds[-1], None)]
            return [(shard, (pfx, a, b)) for a, b in ranges]
        return [(shard, (pfx, None, None))]

    def shard(pfx, a, b):
        got = _range(bucket, pfx, a, b)
        with lock:
            out.extend(got)
        return []

    with ThreadPoolExecutor(threads) as pool:
        pending = [pool.submit(walk, prefix, 0)]
        while pending:
            nxt = []
            for fut in pending:
                nxt += [pool.submit(fn, *args) for fn, args in fut.result()]
            pending = nxt
    return sorted(set(out))
