"""Builds the lab catalog (format 2) that Pragmo and CyberForge read.

    python labs/tools/build_catalog.py --digests digests.json --out catalog.json

Each spec in labs/specs/<group>/<name>.json becomes the lab "<group>/<name>". An image written as
"@build:<machine>" is replaced by the machine image CI just pushed, pinned by digest
("ghcr.io/<owner>/cyberforge-lab-<machine>@sha256:..."), from --digests ({"<machine>": "<ref>"}).
Anything left unpinned, or a machine with no digest, fails the build: the catalog never names an
image by tag. Standard library only.
"""
import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PINNED = re.compile(r"^[a-z0-9][a-z0-9._/:-]*@sha256:[a-f0-9]{64}$")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--digests", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--version", default="0")
    a = ap.parse_args()
    digests = json.loads(pathlib.Path(a.digests).read_text(encoding="utf-8"))
    labs, problems = {}, []
    for f in sorted((ROOT / "specs").rglob("*.json")):
        lab_id = f.relative_to(ROOT / "specs").with_suffix("").as_posix()
        spec = json.loads(f.read_text(encoding="utf-8"))
        for svc in spec.get("services", []):
            img = svc.get("image", "")
            if img.startswith("@build:"):
                machine = img[len("@build:"):]
                if machine not in digests:
                    problems.append(f"{lab_id}: no image was built for machine '{machine}'")
                    continue
                svc["image"] = digests[machine]
            if not PINNED.match(svc["image"]):
                problems.append(f"{lab_id}: service '{svc.get('name')}' image is not pinned by digest: {svc['image']}")
        labs[lab_id] = spec
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    out = {"format": 2, "version": a.version, "labs": labs}
    pathlib.Path(a.out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"catalog: {len(labs)} labs -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
