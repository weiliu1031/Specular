#!/usr/bin/env python3
"""Prepare Specular Lite's local resources and native no-JVM TLA+ runtime."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

SKILL = Path(__file__).resolve().parents[1]
TLX_GIT_URL = "https://github.com/tlaplus-x/tlx"
TLX_GIT_REV = "5adc0d9a630c568cd4ad2f0b3e44ff109f6c23a8"


def cache_dir() -> Path:
    override = os.environ.get("SPECULAR_LITE_CACHE")
    if override:
        return Path(override).expanduser().resolve()
    base = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
    return (base / "specular-lite").expanduser().resolve()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def archive_path(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe archive path: {name}")
    target = root.joinpath(*relative.parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Archive path escapes destination: {name}")
    return target


def extract_archive(archive: Path, destination: Path) -> None:
    """Extract regular files and safe relative links, including on Python 3.10."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                target = archive_path(destination, member.filename)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(member) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output)
        return
    with tarfile.open(archive) as bundle:
        links = []
        for member in bundle:
            target = archive_path(destination, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                source = bundle.extractfile(member)
                if source is None:
                    raise ValueError(f"Missing archive content: {member.name}")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(member.mode & 0o777)
            elif member.issym():
                links.append((target, member.linkname))
            else:
                raise ValueError(f"Unsupported archive member: {member.name}")
        for target, link in links:
            if Path(link).is_absolute() or not (target.parent / link).resolve().is_relative_to(destination.resolve()):
                raise ValueError(f"Unsafe archive link: {link}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(link)


def unpack(archive: Path, destination: Path) -> Path:
    if (destination / ".complete").is_file():
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        staged = Path(temporary) / "content"
        staged.mkdir()
        extract_archive(archive, staged)
        (staged / ".complete").write_text("ready\n")
        try:
            staged.rename(destination)
        except OSError:
            if not (destination / ".complete").is_file():
                raise
    return destination


def ensure_shared() -> Path:
    archive = SKILL / "assets/shared.zip"
    if not archive.is_file():
        raise RuntimeError("Missing assets/shared.zip; install the complete specular-lite skill directory")
    return unpack(archive, cache_dir() / f"shared-{sha256(archive)}")


def _executable(path: Path) -> str | None:
    if path.is_file() and os.access(path, os.X_OK):
        return str(path.resolve())
    return None


def _install_native_into_cache(tlx_name: str, sema_name: str) -> tuple[str, str | None]:
    """Install native tlx (and specular-sema if source is present) into cache_dir()/native."""
    native_root = cache_dir() / "native"
    native_bin = native_root / "bin"
    cached_tlx = _executable(native_bin / tlx_name)
    cached_sema = _executable(native_bin / sema_name)
    if cached_tlx is not None:
        return cached_tlx, cached_sema

    bundle_url = os.environ.get("SPECULAR_NATIVE_BUNDLE_URL")
    if bundle_url:
        print(f"Downloading native bundle from {bundle_url}...", file=sys.stderr, flush=True)
        request = urllib.request.Request(bundle_url, headers={"User-Agent": "Specular-Lite"})
        native_root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=native_root, suffix=".tar.gz", delete=False) as stream:
            tmp_archive = Path(stream.name)
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    shutil.copyfileobj(response, stream)
            except BaseException:
                stream.close()
                tmp_archive.unlink(missing_ok=True)
                raise
        try:
            unpack(tmp_archive, native_root / "bundle")
        finally:
            tmp_archive.unlink(missing_ok=True)
        for found in (native_root / "bundle").rglob(tlx_name):
            if found.is_file() and os.access(found, os.X_OK):
                return str(found.resolve()), _executable(found.parent / sema_name)
        raise RuntimeError(f"Downloaded native bundle did not contain an executable {tlx_name}")

    cargo = shutil.which("cargo")
    if cargo is None:
        raise RuntimeError(
            "Native TLA+ checker 'tlx' not found and 'cargo' is not on PATH. "
            "Install Rust (https://rustup.rs), set SPECULAR_NATIVE_BIN, or set SPECULAR_NATIVE_BUNDLE_URL."
        )

    print(f"Installing native tlx ({TLX_GIT_REV[:10]}) into {native_root}...", file=sys.stderr, flush=True)
    subprocess.run(
        [
            cargo,
            "install",
            "--locked",
            "--git",
            TLX_GIT_URL,
            "--rev",
            TLX_GIT_REV,
            "--root",
            str(native_root),
            "tlx-cli",
        ],
        check=True,
    )
    tlx = _executable(native_bin / tlx_name)
    if tlx is None:
        raise RuntimeError(f"cargo install succeeded but {native_bin / tlx_name} was not found")

    sema_src = SKILL.parents[1] / "tools" / "native-check" if len(SKILL.parents) >= 2 else None
    if sema_src is not None and (sema_src / "Cargo.toml").is_file() and _executable(native_bin / sema_name) is None:
        print(f"Building native specular-sema into {native_root}...", file=sys.stderr, flush=True)
        subprocess.run(
            [cargo, "install", "--path", str(sema_src), "--root", str(native_root)],
            check=True,
        )
    return tlx, _executable(native_bin / sema_name)


def find_native_tools() -> tuple[str, str | None]:
    """Resolve or auto-install native ``tlx`` (and optional ``specular-sema``)."""
    suffix = ".exe" if os.name == "nt" else ""
    tlx_name = f"tlx{suffix}"
    sema_name = f"specular-sema{suffix}"
    native_bin = os.environ.get("SPECULAR_NATIVE_BIN")
    if native_bin:
        directory = Path(native_bin).expanduser().resolve()
        tlx = _executable(directory / tlx_name)
        if tlx is None:
            raise RuntimeError(f"SPECULAR_NATIVE_BIN does not contain an executable {tlx_name}: {directory}")
        return tlx, _executable(directory / sema_name)
    candidates: list[Path] = []
    specular_root = os.environ.get("SPECULAR_ROOT")
    if specular_root:
        candidates.append(Path(specular_root).expanduser() / "_build" / "native" / "bin")
    if len(SKILL.parents) >= 2:
        candidates.append(SKILL.parents[1] / "_build" / "native" / "bin")
    candidates.append(cache_dir() / "native" / "bin")
    for directory in candidates:
        tlx = _executable(directory / tlx_name)
        if tlx is not None:
            return tlx, _executable(directory / sema_name)
    path_tlx = shutil.which(tlx_name)
    if path_tlx is not None:
        tlx = str(Path(path_tlx).resolve())
        sema = _executable(Path(tlx).parent / sema_name)
        if sema is None:
            path_sema = shutil.which(sema_name)
            sema = str(Path(path_sema).resolve()) if path_sema is not None else None
        return tlx, sema
    return _install_native_into_cache(tlx_name, sema_name)


def prepare() -> dict[str, object]:
    shared = ensure_shared()
    tlx, sema = find_native_tools()
    result: dict[str, object] = {
        "backend": "native",
        "tlx": tlx,
        "shared": str(shared),
        "guides": str(shared / "skills"),
    }
    if sema is not None:
        result["sema"] = sema
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(prepare(), indent=2))
    except (OSError, RuntimeError, ValueError, tarfile.TarError, zipfile.BadZipFile) as error:
        print(f"Specular Lite preparation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
