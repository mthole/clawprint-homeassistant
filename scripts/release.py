"""Create a reproducible manual-install ZIP containing only the integration."""

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "custom_components/clawprint"
FILES = (
    "__init__.py",
    "binary_sensor.py",
    "camera.py",
    "client.py",
    "config_flow.py",
    "const.py",
    "entity.py",
    "event.py",
    "sensor.py",
    "manifest.json",
    "strings.json",
    "translations/en.json",
)


def build():
    pending = {str(p.relative_to(BASE)) for p in BASE.rglob("*") if p.suffix in (".py", ".json")}
    if BASE.is_symlink() or any(p.is_symlink() for p in BASE.rglob("*")):
        raise ValueError("Do not package linked component files")
    if pending != set(FILES):
        raise ValueError("Check the component file list")
    manifest = json.loads((BASE / "manifest.json").read_bytes())
    if manifest["domain"] != BASE.name:
        raise ValueError("Unexpected integration")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    zip_path = dist / f"clawprint-homeassistant-{manifest['version']}.zip"
    payload = {str((BASE / f).relative_to(ROOT)): (BASE / f).read_bytes() for f in FILES}
    with ZipFile(zip_path, "w") as archive:
        for name, content in payload.items():
            info = ZipInfo(name)
            info.external_attr = 0o100644 << 16
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, content)
    with ZipFile(zip_path) as archive:
        if archive.namelist() != list(payload) or any(
            archive.read(n) != data for n, data in payload.items()
        ):
            raise ValueError("Unexpected component files in the bundle")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (dist / "SHA256SUMS").write_text(f"{digest}  {zip_path.name}\n")
    print(f"Verified {len(FILES)} files in {zip_path.name}")


if __name__ == "__main__":
    build()
