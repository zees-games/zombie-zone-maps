"""Upload the art slices the given world manifests name (licence.store_pack, and every dependency below it) to the site,
skipping each one the content origin already serves. Called by tools/ship_store.sh after `bsp.py storepack` when
STORE_SITE is set; usable alone after a ship_store run in the same checkout.

Slice versions are content hashes (h1234abcd), which tools/publish_pack.sh refuses (it checks semver); the site's pack API
takes any path-safe version, so this runs gs-cloud's CLI (`gs_cloud_cli.gd publish --upload --resume`) directly on each
slice's source folder under the storepack project. The site signs the manifest. Dependencies go first.

  python3 -P tools/upload_store.py --site URL --token-file F --project DIR --dist DIR [--origin URL] [--cloud DIR] world.json...

With --from-origin URL nothing is built: each slice is copied as that origin serves it (manifest, objects and bundle, every
byte checked against its sha256), so the version that was tested on dev is the version that ships. --project and --dist are
then not used. SSL_CERT_FILE names the CA of a dev origin.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile


def unimported(src):
    """The first import output a slice folder's markers name that is not there, or "" when all are.
    The publisher looks for them in the Godot project around the folder, and with none it ships the sources alone."""
    root = src
    while not os.path.isfile(os.path.join(root, "project.godot")):
        up = os.path.dirname(root)
        if up == root:
            root = ""
            break
        root = up
    for base, _, files in os.walk(src):
        for name in files:
            if not name.endswith(".import"):
                continue
            with open(os.path.join(base, name), encoding="utf-8") as f:
                outs = re.findall(r"res://(\.godot/imported/[^\"]+)", f.read())
            for out in outs:
                if not root or not os.path.isfile(os.path.join(root, out)):
                    return out
    return ""


def served(storecheck, sid, version, **where):
    """storecheck.fetch, waiting out a content origin that answers 429 or 5xx."""
    for attempt in range(6):
        try:
            return storecheck.fetch(sid, version, **where)
        except storecheck.FetchError as e:
            if attempt == 5 or not re.search(r"HTTP (429|5\d\d)", str(e)):
                raise
            time.sleep(10 * (attempt + 1))


def copy_slice(origin, sid, version, out, width=8):
    """Download a published slice into the folder layout GSCloudUploader.upload reads. Raises on any missing or wrong byte."""
    from gsbsp import storecheck
    base = "%s/content/%s/%s" % (origin.rstrip("/"), sid, version)
    ca = os.environ.get("SSL_CERT_FILE")

    def curl(url, to):
        cmd = ["curl", "-sSf", "--retry", "4", "--retry-all-errors", "--max-time", "1800", "-o", to, url]
        subprocess.run(cmd[:1] + (["--cacert", ca] if ca else []) + cmd[1:], check=True, capture_output=True, text=True)

    envelope = os.path.join(out, "manifest.json")
    curl(base + "/manifest.json", envelope)
    with open(envelope, "rb") as f:
        manifest = storecheck._payload(f.read())
    if manifest.get("content_id") != sid or manifest.get("version") != version:
        raise ValueError("%s serves %s@%s there" % (origin, manifest.get("content_id"), manifest.get("version")))
    want = {f["sha256"]: ("objects/%s/%s" % (f["sha256"][:2], f["sha256"]), f["size"]) for f in manifest.get("files", [])}

    def one(item):
        sha, (rel, size) = item
        to = os.path.join(out, rel)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        curl("%s/%s" % (base, rel), to)
        h = hashlib.sha256()
        with open(to, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != sha or os.path.getsize(to) != size:
            raise ValueError("%s/%s is not the file its name says" % (base, rel))

    if manifest.get("bundle"):
        b = manifest["bundle"]
        rel = "bundles/%s.zip" % b["sha256"]
        one((b["sha256"], (rel, b["size"])))
        with zipfile.ZipFile(os.path.join(out, rel)) as z:  # the small objects come out of the bundle, not one request each
            for name in z.namelist():
                data = z.read(name)
                sha = hashlib.sha256(data).hexdigest()
                if sha in want:
                    to = os.path.join(out, want.pop(sha)[0])
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                    with open(to, "wb") as f:
                        f.write(data)
    with concurrent.futures.ThreadPoolExecutor(width) as pool:
        list(pool.map(one, want.items()))
    return len(manifest.get("files", [])), sum(f["size"] for f in manifest.get("files", []))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifests", nargs="+")
    ap.add_argument("--site", required=True, help="the site whose API takes the pack (https://moddingcommunity.com, https://tmcdev.net)")
    ap.add_argument("--token-file", required=True, help="a creator token of the slice owner (gamemann)")
    ap.add_argument("--from-origin", default="", help="copy the slices this origin serves instead of building them")
    ap.add_argument("--project", default="", help="the storepack project (its slices/<name> are the sources)")
    ap.add_argument("--dist", default="", help="the storepack --dist (the locally signed manifests name each slice's dependencies)")
    ap.add_argument("--origin", default="https://content.gamespice.net", help="the content origin to check first")
    ap.add_argument("--cloud", default=os.path.expanduser("~/godot/gs-cloud"))
    ap.add_argument("--bsp", default=os.path.expanduser("~/godot/gs-map-convert"), help="gs-map-convert (for gsbsp.storecheck)")
    ap.add_argument("--godot", default=os.environ.get("GODOT", "godot"))
    ap.add_argument("--prefix", default="store-")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.from_origin and not (a.project and a.dist):
        ap.error("--project and --dist are needed without --from-origin")
    sys.path.insert(0, a.bsp)
    from gsbsp import storecheck

    order, seen = [], set()

    def visit(sid, version):
        if (sid, version) in seen:
            return
        seen.add((sid, version))
        local = served(storecheck, sid, version, origin=a.from_origin) if a.from_origin \
            else storecheck.fetch(sid, version, dist=a.dist)
        if local is None:
            sys.exit("upload_store: %s@%s is not in %s (run tools/ship_store.sh first)" % (sid, version, a.from_origin or a.dist))
        deps = [(d["id"], d["version"]) for d in local.get("dependencies", [])]
        for d in deps:
            visit(*d)
        order.append((sid, version, deps))

    for p in a.manifests:
        with open(p) as f:
            pack = json.load(f)["licence"].get("store_pack")
        if not pack:
            print("upload_store: %s has no licence.store_pack, skipped" % p, file=sys.stderr)
            continue
        for s in pack.get("shared", []):
            visit(s["id"], s["version"])
        visit(pack["id"], pack["version"])

    cli = os.path.join(a.cloud, "addons/gs_cloud/publish/gs_cloud_cli.gd")
    there = failed = 0
    sent = []
    for sid, version, deps in order:
        if served(storecheck, sid, version, origin=a.origin) is not None:
            there += 1
            continue
        repo = sid.split("/", 1)[1]
        src = a.from_origin or os.path.join(os.path.abspath(a.project), "slices",
                                            repo[len(a.prefix):] if repo.startswith(a.prefix) else repo)
        if not a.from_origin and not os.path.isdir(src):
            print("upload_store: %s@%s: no source folder %s" % (sid, version, src), file=sys.stderr)
            failed += 1
            continue
        lost = "" if a.from_origin else unimported(src)
        if lost:
            print("upload_store: %s@%s: %s is not in a project around %s; it would ship sources no game can load"
                  % (sid, version, lost, src), file=sys.stderr)
            failed += 1
            continue
        print("upload_store: %s@%s (%d dependencies) from %s" % (sid, version, len(deps), src), flush=True)
        if a.dry_run:
            continue
        with tempfile.TemporaryDirectory() as out:
            cmd = [a.godot, "--headless", "--path", a.cloud, "--script", cli, "--", "publish", "--upload", "--resume",
                   "--token-file", os.path.abspath(a.token_file), "--site", a.site, "--source", src, "--out", out,
                   "--id", repo, "--version", version]
            for d in deps:
                cmd += ["--depends", "%s@%s" % d]
            if a.from_origin:
                try:
                    count, size = copy_slice(a.from_origin, sid, version, out)
                except (OSError, ValueError, subprocess.SubprocessError) as e:
                    print("upload_store: %s@%s: copy failed: %s %s" % (sid, version, e, getattr(e, "stderr", "") or ""),
                          file=sys.stderr)
                    failed += 1
                    continue
                cmd = [a.godot, "--headless", "--path", a.cloud, "--script",
                       os.path.join(os.path.dirname(os.path.abspath(__file__)), "upload_copied.gd"), "--",
                       a.site.rstrip("/"), os.path.abspath(a.token_file), repo, version, out, str(count), str(size)]
            for attempt in range(8):
                r = subprocess.run(cmd, timeout=7200, capture_output=True, text=True)
                wait = re.search(r"rate_limited.*?in (\d+)s", r.stdout + r.stderr)
                if r.returncode == 0 or not wait:
                    break
                time.sleep(int(wait.group(1)) + 2)  # the site caps claims per minute
        tail = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and not l.lstrip().startswith("[")][-6:]
        if r.returncode != 0:
            print("upload_store: %s@%s FAILED rc=%d:\n  %s" % (sid, version, r.returncode, "\n  ".join(tail)), file=sys.stderr)
            failed += 1
            continue
        sent.append((sid, version))
    # Last, not after each upload: the origin's cache keeps the 404 of the check above for a few minutes.
    until = time.time() + 600
    for sid, version in sent:
        while served(storecheck, sid, version, origin=a.origin) is None:
            if time.time() > until:
                print("upload_store: %s@%s uploaded but %s does not serve it" % (sid, version, a.origin), file=sys.stderr)
                failed += 1
                break
            time.sleep(15)
    print("upload_store: %d slices: %d uploaded, %d already served, %d failed" % (len(order), len(sent), there, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
