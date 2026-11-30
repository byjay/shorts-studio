"""R2 upload for finished renders (S3-compatible API).

R2 has no egress fee, so the master MP4 lives there and the Worker streams it
back through `/api/assets/<key>` behind the admin token. Credentials are scoped
to one bucket and never leave the GitHub Actions secrets store.

Env:
    R2_ACCOUNT_ID          Cloudflare account id
    R2_BUCKET              bucket name (default: shorts-studio)
    R2_ACCESS_KEY_ID       R2 API token access key
    R2_SECRET_ACCESS_KEY   R2 API token secret
    R2_PREFIX              key prefix (default: renders)

    python3 -m studio.r2 out/gisa-01-commute/gisa-01-commute.mp4 --short gisa-01-commute
"""
from __future__ import annotations

import argparse
import json
import os
import sys

CONTENT_TYPES = {".mp4": "video/mp4", ".srt": "application/x-subrip",
                 ".png": "image/png", ".jpg": "image/jpeg", ".json": "application/json"}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def configured() -> bool:
    return all(_env(k) for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"))


def client():
    """boto3 client for R2, or None when boto3/credentials are absent."""
    if not configured():
        return None
    try:
        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore
    except ImportError:
        print("r2: boto3 not installed (pip install boto3) — skipping upload", file=sys.stderr)
        return None
    return boto3.client(
        "s3",
        endpoint_url=f"https://{_env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com",
        aws_access_key_id=_env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=_env("R2_SECRET_ACCESS_KEY"),
        config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
        region_name="auto",
    )


def upload_file(path: str, key: str) -> str | None:
    c = client()
    if c is None:
        return None
    bucket = _env("R2_BUCKET", "shorts-studio")
    ctype = CONTENT_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
    c.upload_file(path, bucket, key, ExtraArgs={
        "ContentType": ctype,
        "CacheControl": "private, max-age=300",
    })
    return key


def upload_video(mp4: str, short_id: str, fingerprint: str | None = None) -> str | None:
    """Master + subtitle to R2; returns the MP4 key (or None when skipped)."""
    prefix = _env("R2_PREFIX", "renders").strip("/")
    key = f"{prefix}/{short_id}/{os.path.basename(mp4)}"
    done = upload_file(mp4, key)
    if done is None:
        return None
    srt = os.path.splitext(mp4)[0] + ".srt"
    if os.path.exists(srt):
        upload_file(srt, os.path.splitext(key)[0] + ".srt")
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--short", required=True)
    a = ap.parse_args()
    key = upload_video(a.path, a.short)
    print(json.dumps({"ok": key is not None, "key": key, "configured": configured()}))
    return 0 if key else 1


if __name__ == "__main__":
    raise SystemExit(main())
