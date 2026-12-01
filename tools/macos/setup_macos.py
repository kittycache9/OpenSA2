#!/usr/bin/env python3
"""setup_macos: prepare the pinned tools for the experimental macOS build (docs/macos.md).

Each step writes only under private/ and checks its inputs first. Run the steps in order:

  remill   --mac-zip remill_macos-11_packages.zip --ubuntu-zip remill_ubuntu-20.04_packages.zip
           remill 5.0.7's macOS package (x86_64, runs under Rosetta) into
           private/lifters/remill-mac, with two changes:
           * its semantics/x86.bc is replaced by the Ubuntu package's (the pinned one, tools.remill):
             the macOS build's x86.bc calls Darwin's __fpclassifyl, which tools/s8/f80_double.py
             refuses, and its lifted modules differ from the receipts;
           * remill-lift-14's built-in /usr/local/share/remill/14/semantics, a fixed-length string,
             is rewritten to tools/s3/whole_image/common.py's remill_mac_semantics_link(), a
             per-user path of the same length, and the binary is signed ad hoc again. macOS has no
             unshare or bind mount; common.remill_cmd points that link at the package per lift.
  ghidra   builds the pinned Ghidra's decompiler helper from the source in its own release zip
           (the zip ships Linux and Windows helpers only) into Ghidra/Features/Decompiler/os/mac_arm_64.
  links    --zig PATH --jdk PATH: the pinned tool paths of tools/pins.json (tools.zig.path,
           tools.java.path) as links to a macOS zig 0.15.2 and a JDK 21 or later.
  sdl3     the pinned SDL3 tarball (tools.sdl3) with patches/sdl3, built with CMake into
           private/s5-tools/install-mac-sdl3, with the pinned SDL_VENDOR_INFO.
  dxvk     meson's configure of the pinned DXVK checkout (tools.dxvk.path) into
           private/s5-tools/build/dxvk-mac (compile_commands.json for the shader translator's
           flags) and its dxbc-spirv library.

    .venv/bin/python tools/macos/setup_macos.py remill --mac-zip ... --ubuntu-zip ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "s3" / "whole_image"))
PINS = json.loads((ROOT / "tools" / "pins.json").read_text())["tools"]
# remill v5.0.7's macOS release asset (not in tools/pins.json, which pins the Linux build).
REMILL_MAC_ZIP_SHA256 = "9fadcdeee8fb33459408dd7bdfc093808ee4c78110a2eda5cf404652d1d74520"
REMILL_SEMANTICS = b"/usr/local/share/remill/14/semantics"
S5 = ROOT / "private" / "s5-tools"
SDL3_INSTALL = S5 / "install-mac-sdl3"
DXVK_BUILD = S5 / "build" / "dxvk-mac"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(cmd: list[str], **kw) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def need_mac() -> None:
    if sys.platform != "darwin":
        raise SystemExit("setup_macos.py is for macOS hosts")


def tgz_member(zip_path: Path, suffix: str, out_dir: Path) -> Path:
    """The one .tar.gz under `suffix` in a remill release zip, extracted to out_dir."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.endswith(".tar.gz") and suffix in n]
        if len(names) != 1:
            raise SystemExit(f"{zip_path}: expected one {suffix} tarball, found {names}")
        target = out_dir / Path(names[0]).name
        with z.open(names[0]) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    return target


def step_remill(a: argparse.Namespace) -> None:
    need_mac()
    import common as C  # noqa: PLC0415
    mac_zip, ubuntu_zip = Path(a.mac_zip), Path(a.ubuntu_zip)
    if sha256(mac_zip) != REMILL_MAC_ZIP_SHA256:
        raise SystemExit(f"{mac_zip} is not remill v5.0.7's remill_macos-11_packages.zip")
    if sha256(ubuntu_zip) != PINS["remill"]["tarball_sha256"]:
        raise SystemExit(f"{ubuntu_zip} is not the pinned {PINS['remill']['url']}")
    dest = ROOT / "private" / "lifters" / "remill-mac"
    if dest.exists():
        raise SystemExit(f"{dest} exists: move it away first")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        mac_tgz = tgz_member(mac_zip, "macos-11_llvm14_tgz_package", t)
        lin_tgz = tgz_member(ubuntu_zip, "ubuntu-20.04_llvm14_tgz_package", t)
        dest.mkdir(parents=True)
        with tarfile.open(mac_tgz) as tf:
            tf.extractall(dest, filter="data")
        semantics = dest / "usr/local/share/remill/14/semantics"
        with tarfile.open(lin_tgz) as tf:
            member = tf.getmember("usr/local/share/remill/14/semantics/x86.bc")
            data = tf.extractfile(member).read()
        (semantics / "x86.bc").rename(semantics / "x86.bc.macos-build")
        (semantics / "x86.bc").write_bytes(data)
    lift = dest / "usr/local/bin/remill-lift-14"
    blob = bytearray(lift.read_bytes())
    new = (C.remill_mac_semantics_link() + "/semantics").encode()
    if blob.count(REMILL_SEMANTICS) != 1 or len(new) != len(REMILL_SEMANTICS):
        raise SystemExit(f"{lift}: the semantics path is not there once, or the new one differs in length")
    at = blob.index(REMILL_SEMANTICS)
    blob[at:at + len(new)] = new
    lift.write_bytes(bytes(blob))
    run(["codesign", "-f", "-s", "-", str(lift)])
    print(f"remill ready in {dest.relative_to(ROOT)}; semantics through {new.decode()}")


def step_ghidra(a: argparse.Namespace) -> None:
    need_mac()
    ghidra = ROOT / PINS["ghidra"]["path"]
    src = ghidra / "Ghidra/Features/Decompiler/src/decompile/cpp"
    if not (src / "Makefile").is_file():
        raise SystemExit(f"no decompiler source under {src}: unzip the pinned Ghidra there first")
    run(["make", f"-j{os.cpu_count() or 4}", "ghidra_opt"], cwd=src)
    out = ghidra / "Ghidra/Features/Decompiler/os/mac_arm_64"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "ghidra_opt", out / "decompile")
    print(f"decompiler helper: {(out / 'decompile').relative_to(ROOT)}")


def step_links(a: argparse.Namespace) -> None:
    for key, target in (("zig", Path(a.zig)), ("java", Path(a.jdk))):
        if not target.exists():
            raise SystemExit(f"{target} does not exist")
        link = ROOT / PINS[key]["path"]
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target.resolve())
        print(f"{link.relative_to(ROOT)} -> {target.resolve()}")


def step_sdl3(a: argparse.Namespace) -> None:
    need_mac()
    pin = PINS["sdl3"]
    tarball = ROOT / pin["path"]
    if not tarball.is_file() or sha256(tarball) != pin["sha256"]:
        raise SystemExit(f"{tarball} is missing or not the pinned SDL3 ({pin['url']})")
    work = S5 / "src-mac"
    tree = work / f"SDL3-{pin['version']}"
    if tree.exists():
        shutil.rmtree(tree)
    work.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tarball) as tf:
        tf.extractall(work, filter="data")
    for patch in sorted((ROOT / "patches" / "sdl3").glob("*.patch")):
        run(["patch", "-p1", "--fuzz=0", "-i", str(patch)], cwd=tree)
    build = S5 / "build" / "sdl3-mac"
    if build.exists():
        shutil.rmtree(build)
    run(["cmake", "-G", "Ninja", "-S", str(tree), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
         "-DCMAKE_OSX_ARCHITECTURES=arm64", "-DCMAKE_OSX_DEPLOYMENT_TARGET=13.0",
         f"-DCMAKE_INSTALL_PREFIX={SDL3_INSTALL}", "-DSDL_SHARED=ON", "-DSDL_STATIC=OFF",
         "-DSDL_TESTS=OFF", "-DSDL_EXAMPLES=OFF", "-DSDL_TEST_LIBRARY=OFF",
         f"-DSDL_VENDOR_INFO={pin['vendor_info']}"])
    run(["cmake", "--build", str(build)])
    run(["cmake", "--install", str(build)])
    print(f"SDL3 installed in {SDL3_INSTALL.relative_to(ROOT)}")


def step_dxvk(a: argparse.Namespace) -> None:
    need_mac()
    pin = PINS["dxvk"]
    src = ROOT / pin["path"]
    head = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != pin["commit"]:
        raise SystemExit(f"{src} is not DXVK at {pin['commit']} (found {head or 'no checkout'})")
    if not (SDL3_INSTALL / "lib" / "libSDL3.0.dylib").is_file():
        raise SystemExit("run the sdl3 step first")
    meson = shutil.which("meson") or str(ROOT / ".venv" / "bin" / "meson")
    if DXVK_BUILD.exists():
        shutil.rmtree(DXVK_BUILD)
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET="13.0")
    run([meson, "setup", str(DXVK_BUILD), str(src), "--buildtype", "release",
         "-Denable_d3d9=true", "-Denable_d3d8=false", "-Denable_d3d10=false", "-Denable_d3d11=false",
         "-Denable_dxgi=false", "-Dnative_sdl3=enabled", "-Dnative_sdl2=disabled", "-Dnative_glfw=disabled",
         f"-Dcmake_prefix_path={SDL3_INSTALL}"], env=env)
    run(["ninja", "-C", str(DXVK_BUILD), "subprojects/dxbc-spirv/libdxbc_spv.a"], env=env)
    print(f"DXVK configured in {DXVK_BUILD.relative_to(ROOT)}, dxbc-spirv built")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="step", required=True)
    r = sp.add_parser("remill")
    r.add_argument("--mac-zip", required=True)
    r.add_argument("--ubuntu-zip", required=True)
    sp.add_parser("ghidra")
    lk = sp.add_parser("links")
    lk.add_argument("--zig", required=True)
    lk.add_argument("--jdk", required=True)
    sp.add_parser("sdl3")
    sp.add_parser("dxvk")
    a = ap.parse_args()
    {"remill": step_remill, "ghidra": step_ghidra, "links": step_links, "sdl3": step_sdl3,
     "dxvk": step_dxvk}[a.step](a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
