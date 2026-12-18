"""Copy the canonical instructions, build both Linux artifacts and hash them."""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
shutil.copyfile(ROOT.parent / "skills/demarly/HERMES-INSTRUCTIONS.md", ROOT / "HERMES-INSTRUCTIONS.md")
DIST.mkdir(exist_ok=True)
checksums = []
for arch in ("amd64", "arm64"):
    name = f"demarly-vps-linux-{arch}"
    artifact = DIST / name
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-o", str(artifact), "."],
        cwd=ROOT,
        env={**os.environ, "CGO_ENABLED": "0", "GOOS": "linux", "GOARCH": arch},
        check=True,
    )
    with artifact.open("rb") as built:
        digest = hashlib.file_digest(built, "sha256").hexdigest()
    checksums.append(f"{digest}  {name}")
(DIST / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii", newline="\n")
