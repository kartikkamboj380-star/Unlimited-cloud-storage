#!/usr/bin/env python3
"""Publish the encrypted deployment payload to the ``deploy-payload`` branch.

The payload is encrypted (see ``encrypt_payload.py``), so the branch only ever
contains ciphertext. The deployment host fetches it, decrypts it locally and
never exposes the secrets in a log or in the repository history.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"


def api(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise SystemExit(f"GitHub API {method} {path} failed: {exc.code} {detail}") from None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--branch", default="deploy-payload")
    parser.add_argument("--file", default="deploy/payload.b64")
    parser.add_argument("--payload", default="payload.b64")
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    args = parser.parse_args()

    if not args.repo or not args.token:
        print("--repo and --token are required", file=sys.stderr)
        return 1

    owner, _, name = args.repo.partition("/")
    with open(args.payload, "rb") as handle:
        content = base64.b64encode(handle.read()).decode()

    # make sure the branch exists (based on the default branch)
    try:
        api("GET", f"/repos/{owner}/{name}/git/ref/heads/{args.branch}", args.token)
    except SystemExit:
        base = api("GET", f"/repos/{owner}/{name}/git/ref/heads/main", args.token)
        sha = base["object"]["sha"]
        api("POST", f"/repos/{owner}/{name}/git/refs", args.token, {"ref": f"refs/heads/{args.branch}", "sha": sha})

    # create or update the payload file
    existing_sha = None
    try:
        info = api("GET", f"/repos/{owner}/{name}/contents/{args.file}?ref={args.branch}", args.token)
        existing_sha = info.get("sha")
    except SystemExit:
        existing_sha = None

    body = {
        "message": "chore: refresh encrypted deployment payload",
        "content": content,
        "branch": args.branch,
    }
    if existing_sha:
        body["sha"] = existing_sha
    api("PUT", f"/repos/{owner}/{name}/contents/{args.file}", args.token, body)
    print(f"published encrypted payload to {args.branch}:{args.file} ({len(content)} bytes of ciphertext)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
