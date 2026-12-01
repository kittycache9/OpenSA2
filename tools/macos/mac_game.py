#!/usr/bin/env python3
"""mac_game: link the game for macOS on Apple Silicon (arm64-apple-macos).

Experimental (docs/macos.md), modelled on tools/s8/android_game.py's link.

Inputs:
  --objects DIR  a tools/s8/perf_f80.py build of the lifted image for `aarch64-macos` (zig's
                 triple; Apple reserves x18 as Android does, and zig's macOS target leaves it
                 alone), in the double f80 mode: build.jsonl, summary.json, f80_shims.o.

What differs from the Linux and Android links:

* **No `--wrap`.** Apple's linker has no GNU `-wrap`. For each wrapped function X, the object
  that defines X is compiled again with X renamed to `__real_X` (a lifted module by renaming
  its folded IR, a runtime file with `-DX=__real_X`), and the link aliases X to `__wrap_X`
  (`-alias ___wrap_X _X`): every other reference to X reaches the wrapper, and the wrapper's
  `__real_X` the original, as GNU ld's `--wrap` gives for references between objects.
* **Apple's toolchain** compiles the runtime, the tables and the hooks
  (`clang -target arm64-apple-macos13`) and links (`clang++`), with the runtime's
  `-ffp-contract=off` (tools/s7/arm64_link.py). The lifted extras' registration is compiled by
  the pinned zig, as on Android.
* **No exe overlay** unless one exists: without it the game loads the unpacked executable.

Subcommands:
  extras  tools/s4/lift_extra.py's last step (rejections, the registration C, the object list)
          over the state tools/s4/rebuild_image.py restores, which has no object list yet.
  link    compile the C and link private/generated/macos/<variant>/sa2-game.

    source tools/env.sh
    .venv/bin/python tools/macos/mac_game.py extras
    .venv/bin/python tools/s8/perf_f80.py build --target aarch64-macos --mode double \\
        --out private/generated/macos/objects-double --jobs 8
    .venv/bin/python tools/macos/mac_game.py link --variant game
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("tools/s4", "tools/s3/whole_image", "tools/s7", "tools/spike", "tools/s8"):
    sys.path.insert(0, str(ROOT / sub))

import android_game as AG  # noqa: E402  its plan, helpers and lifted-input checks

ZIG_TRIPLE = "aarch64-macos"
APPLE_TARGET = "arm64-apple-macos13"
GEN = ROOT / "private" / "generated"
MAC = GEN / "macos"
OBJECTS = MAC / "objects-double"
FP_FLAGS = ("-ffp-contract=off",)
BINARY = "sa2-game"


def sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def compile_job(job: tuple) -> dict:
    name, cmd, obj = job
    t0 = time.time()
    if obj.exists():
        obj.unlink()
    p = sh(cmd, timeout=7200)
    rec = {"rc": p.returncode, "seconds": round(time.time() - t0, 2)}
    if p.returncode:
        rec["stderr_tail"] = p.stderr[-3000:]
    return {name: rec}


def wrapped_objects(objects: Path, wraps: list[str], work: Path) -> tuple[dict, list[str]]:
    """{object name in the link directory: the recompiled object} for every wrapped function the
    lifted image defines, and the wraps it does not define (runtime functions: aliased only)."""
    import cross_build as XB  # noqa: PLC0415
    import f80_double as D  # noqa: PLC0415
    pops = XB.populations()
    by_va = {}
    for pop, mods in pops.items():
        for va, src in mods:
            by_va.setdefault(va, (pop, src))
    out, missing = {}, []
    wdir = work / "wrapped"
    wdir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for w in wraps:
        m = re.fullmatch(r"sub_([0-9a-f]+)", w)
        va = int(m.group(1), 16) if m else None
        if va is None or va not in by_va:
            missing.append(w)
            continue
        pop, src = by_va[va]
        text, _st = D.legalize(Path(src).read_text(errors="replace"))
        if not re.search(rf"^define [^\n]*@{w}\(", text, re.M):
            missing.append(w)
            continue
        text = re.sub(rf"@{w}\b", f"@__real_{w}", text)
        ir = wdir / f"{w}.ll"
        ir.write_text(text)
        obj = wdir / f"ir_{va:08X}.o"
        cmd = XB.compile_command(pop, ZIG_TRIPLE, ir, obj)
        jobs.append((f"{pop}/ir_{va:08X}.o", cmd, obj))
    with cf.ThreadPoolExecutor(8) as ex:
        results = list(ex.map(compile_job, jobs))
    for (name, _cmd, obj), r in zip(jobs, results):
        rec = r[name]
        if rec["rc"]:
            raise SystemExit(f"wrapped module {name} did not compile: {rec.get('stderr_tail', '')[-1500:]}")
        out[name] = obj
    return out, missing


def link(args: argparse.Namespace) -> int:
    import common as C  # noqa: PLC0415
    import link_s4 as L4  # noqa: PLC0415
    src = ROOT
    objects = Path(args.objects).resolve()
    summary = json.loads((objects / "summary.json").read_text())
    if summary.get("target") != ZIG_TRIPLE or summary.get("f80_mode") != "double":
        raise SystemExit(f"{objects} is not a double-mode {ZIG_TRIPLE} perf_f80 build")
    work = MAC / "work" / args.variant
    out = MAC / args.variant
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    try:
        plan = AG.plan_for(args.variant, src, work)
    except SystemExit as e:
        if "overlay" not in str(e) or args.variant != "game":
            raise
        plan = None
    if plan is None:  # the game plan without the shipped-exe overlay
        RB = AG.release_modules()
        m = RB.source_modules(src)
        tr, pr, rr = m["TR"], m["PR"], m["RR"]
        extra, _ = RB.link_inputs()
        obs = work / RB.OBSERVER
        obs.write_text(RB.observer_source(src, RB.state_words(src)))
        hooks = [obs, src / pr.RECORDER]
        plan = {"variant": "game", "main": src / rr.MAIN, "extra": extra + hooks,
                "hooks": [AG.rel(h) for h in hooks], "wraps": [tr.WRAP] + list(pr.WRAPS),
                "overlay": None, "env_lines": RB.env_lines(m)}
        print("mac_game: no exe overlay table; the game will load the unpacked executable", file=sys.stderr)
    wraps = list(L4.PRODUCTION_WRAPS) + list(plan["wraps"])
    lifted = AG.lifted_inputs(objects, work / "linkdir")
    wobj, runtime_wraps = wrapped_objects(objects, wraps, work)
    # the link directory holds the map and arm objects by name; the wrapped ones replace theirs
    whole = []
    for name in lifted["whole"]:
        key_map, key_arm = f"map/{name}", f"arms/{name}"
        whole.append(str(wobj.get(key_map) or wobj.get(key_arm) or name))
    extras = [str(wobj.get(f"extra/{Path(x).name}", x)) for x in lifted["extras"]]
    common = [L4.OPT, "-w", *FP_FLAGS, "-I", str(src / "runtime"), "-I", str(C.REMILL_INC)]
    cflags = ["clang", f"-target", APPLE_TARGET] + common + ["-c"]
    cxxflags = ["clang++", "-target", APPLE_TARGET] + common + ["-std=c++17", "-c"]
    zflags = [str(AG.ZIG), "cc", "-target", ZIG_TRIPLE] + common + ["-c"]
    table = GEN / "s3" / "link" / AG.TAG / "function_table_whole.c"
    sources = [(s, src / "runtime" / s, cflags) for s in L4.RUNTIME_C]
    sources += [(s, src / "runtime" / s, cxxflags) for s in L4.RUNTIME_CXX]
    sources.append(("function_table_whole.c", table, cflags))
    if plan["overlay"] is not None:
        sources.append((L4.exe_overlay_object(AG.sha256(plan["overlay"])), plan["overlay"], cflags))
    sources += [(f"extra{k}_{x.stem}.c", x, zflags if x.name.startswith("extra_functions.") else cflags)
                for k, x in enumerate(plan["extra"])]
    sources.append(("main.c", plan["main"], cflags))
    objdir = work / "obj"
    objdir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for name, path, flags in sources:
        if not Path(path).is_file():
            raise SystemExit(f"{path} is not there ({name})")
        obj = objdir / (Path(name).stem + ".o")
        jobs.append((name, flags + [str(path), "-o", str(obj)], obj))
    t0 = time.time()
    log = {}
    with cf.ThreadPoolExecutor(max(1, args.jobs)) as ex:
        for done in ex.map(compile_job, jobs):
            log.update(done)
    bad = {k: v for k, v in log.items() if v.get("rc")}
    if bad:
        raise SystemExit("compile failed: " + "; ".join(f"{k}: {v.get('stderr_tail', '')[-1200:]}"
                                                        for k, v in bad.items()))
    # Wraps of the runtime's own functions: the object that defines X is compiled again with
    # -DX=__real_X, so its definition (and its own calls, which GNU ld's --wrap leaves alone too)
    # become __real_X, and the alias sends every other reference to __wrap_X.
    redo: dict[int, list[str]] = {}
    for i, (name, cmd, obj) in enumerate(jobs):
        p = sh(["nm", "-g", "--defined-only", str(obj)])
        defined = {l.split()[-1][1:] for l in p.stdout.splitlines() if l.strip()}
        for w in runtime_wraps:
            if w in defined:
                redo.setdefault(i, []).append(w)
    for i, ws in redo.items():
        name, cmd, obj = jobs[i]
        at = cmd.index("-c")
        jobs[i] = (name, cmd[:at] + [f"-D{w}=__real_{w}" for w in ws] + cmd[at:], obj)
    with cf.ThreadPoolExecutor(max(1, args.jobs)) as ex:
        for done in ex.map(compile_job, [jobs[i] for i in redo]):
            log.update(done)
    bad = {k: v for k, v in log.items() if v.get("rc")}
    if bad:
        raise SystemExit("recompile failed: " + "; ".join(f"{k}: {v.get('stderr_tail', '')[-1200:]}"
                                                          for k, v in bad.items()))
    runtime_renamed = {jobs[i][0]: ws for i, ws in redo.items()}
    unresolved = sorted(set(runtime_wraps) - {w for ws in redo.values() for w in ws})
    if unresolved:
        print(f"mac_game: wraps no object defines (left to the alias alone): {unresolved}", file=sys.stderr)
    compile_seconds = round(time.time() - t0, 1)
    binary = out / BINARY
    tmp = out / (BINARY + ".tmp")
    tmp.unlink(missing_ok=True)
    aliases = []
    for w in wraps:
        aliases += [f"-Wl,-alias,___wrap_{w},_{w}"]
    rsp = work / "link.rsp"
    words = (["-target", APPLE_TARGET, L4.OPT, "-Wl,-headerpad_max_install_names"] + aliases
             + [str(o) for _, _, o in jobs] + extras + [str(objects / "f80_shims.o")] + whole
             + ["-o", str(tmp)])
    rsp.write_text("\n".join(words) + "\n")
    t1 = time.time()
    p = sh(["clang++", f"@{rsp}"], cwd=str(work / "linkdir"), timeout=7200)
    rec = {"schema": "sa2-macos-link/v0", "variant": args.variant, "target": APPLE_TARGET,
           "wraps": wraps, "wraps_recompiled": sorted(wobj), "wraps_runtime_only": runtime_wraps,
           "runtime_renamed": runtime_renamed,
           "compile_seconds": compile_seconds, "link_seconds": round(time.time() - t1, 1),
           "returncode": p.returncode, "stderr_tail": p.stderr[-6000:]}
    if p.returncode == 0 and tmp.is_file():
        os.replace(tmp, binary)
        rec["binary"] = AG.rel(binary)
        rec["binary_bytes"] = binary.stat().st_size
        if plan["env_lines"]:
            (out / "game.env").write_text("\n".join(plan["env_lines"]) + "\n")
    (out / "link.rec").write_text(json.dumps(rec, indent=1) + "\n")
    print(json.dumps({k: rec.get(k) for k in ("variant", "returncode", "compile_seconds", "link_seconds",
                                               "binary", "binary_bytes", "wraps_runtime_only")}, indent=1))
    if p.returncode:
        print(p.stderr[-6000:], file=sys.stderr)
    return p.returncode


def extras(args: argparse.Namespace) -> int:
    import lift_extra as LE  # noqa: PLC0415
    tag, lift_tag, arms_tag = AG.TAG, "next", "next"
    state_path = LE.LINKDIR / f"extra_functions.{tag}.json"
    state = json.loads(state_path.read_text())
    defined = {f"sub_{va:x}" for va, _e, _n in LE.module_ranges(lift_tag, arms_tag)}
    rejected = []
    while True:      # lift_extra.py main's fixpoint, unchanged
        avail = defined | {f"sub_{int(r['va'], 16):x}" for r in state["rows"]
                           if r.get("compiled") and not r.get("rejected")}
        changed = False
        for r in state["rows"]:
            if not r.get("compiled") or r.get("rejected"):
                continue
            missing = [d for d in r.get("declares_sub", []) if d not in avail]
            if missing:
                r["rejected"] = True
                r["rejected_why"] = ("declares " + ", ".join(missing[:4])
                                     + ", which no module in this build defines")
                rejected.append(r["va"])
                changed = True
        if not changed:
            break
    state["rejected"] = len(rejected)
    state["rejected_head"] = rejected[:20]
    good = [r for r in state["rows"] if r.get("compiled") and not r.get("rejected")]
    LE.emit_registry(good, LE.LINKDIR / f"extra_functions.{tag}.c", tag)
    state.update(tag=tag, lift_tag=lift_tag, arms_tag=arms_tag, registered=len(good),
                 attempted=len(state["rows"]), objects=[r["object"] for r in good],
                 registry_c=str(LE.LINKDIR / f"extra_functions.{tag}.c"))
    state_path.write_text(json.dumps(state, indent=1) + "\n")
    print(f"{len(good)} of {len(state['rows'])} extras registered, {len(rejected)} rejected")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    lk = sp.add_parser("link")
    lk.add_argument("--variant", default="game", choices=("game", "boot"))
    lk.add_argument("--objects", default=str(OBJECTS))
    lk.add_argument("--jobs", type=int, default=8)
    sp.add_parser("extras")
    a = ap.parse_args()
    return extras(a) if a.cmd == "extras" else link(a)


if __name__ == "__main__":
    raise SystemExit(main())
