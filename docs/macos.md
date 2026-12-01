# Build and run on macOS (experimental)

This guide builds OpenSA2 natively for Apple Silicon Macs. It is experimental: it has been tested on one Mac (Apple M5, macOS 26.6) through the startup self-test and live play of menus and a stage. It is not a supported platform and has no prebuilt download. Everything below runs from the repository root, and every input and output stays under the ignored `private/` directory.

The Mac build uses the same translation as Linux. The differences are in the host: SDL3's GPU API runs on Vulkan through [MoltenVK](https://github.com/KhronosGroup/MoltenVK) on Metal, the player runs from a minimal app bundle, and the game is linked with Apple's linker. Linux, Windows, and Android builds are unchanged by the macOS files.

## What you need

- An Apple Silicon Mac with macOS 13 or later, Rosetta 2, and the Xcode Command Line Tools (`xcode-select --install`).
- CMake, Ninja, libpng, and zstd, for example from Homebrew: `brew install cmake ninja libpng zstd`.
- A JDK 21 or later for Ghidra, for example `brew install openjdk`.
- An x86_64 Python 3.13 for `.venv`. `iced-x86` 1.21.0 has no Apple Silicon wheel, and its Intel wheel runs under Rosetta. With [uv](https://docs.astral.sh/uv/): `uv python install cpython-3.13-macos-x86_64`.
- The pinned downloads, each from its official release: Ghidra 12.1.3, Zig 0.15.2 for `aarch64-macos`, the SDL3 3.4.16 tarball at its pinned path, the DXVK 3.1.1 checkout at its pinned path, and the X-Hax `sa2-mod-loader` checkout at its pinned commit (see `tools/pins.json`).
- Remill 5.0.7's `remill_macos-11_packages.zip` and the pinned `remill_ubuntu-20.04_packages.zip`. The Mac build takes the semantics file `x86.bc` from the Ubuntu package (see "Known limits").
- `MoltenVK-macos.tar` from the [MoltenVK releases](https://github.com/KhronosGroup/MoltenVK/releases), unpacked into `private/moltenvk`. Version 1.4.2 is the one tested.
- Your own copies of `sonic2app.exe` and the unpacked executable in `private/exe/`, made as in [Make the unpacked executable](getting-started.md#make-the-unpacked-executable). Steamless runs on a Mac under Wine or CrossOver, and `tools/normalize_unpacked.py` checks the result against the pin.

## Set up the tools

1. Create the Python environment with the x86_64 interpreter and install the requirements and Meson:

   ```bash
   uv venv --python cpython-3.13-macos-x86_64 .venv
   uv pip install --python .venv/bin/python -r requirements.txt meson==1.7.0
   mkdir -p private/generated
   ```

2. Unzip Ghidra 12.1.3 to its pinned path, then build its decompiler helper from the source in the zip. The release zip ships helpers for Linux and Windows only.

   ```bash
   .venv/bin/python tools/macos/setup_macos.py ghidra
   ```

3. Link the pinned Zig and Java paths to your macOS Zig 0.15.2 and your JDK home:

   ```bash
   .venv/bin/python tools/macos/setup_macos.py links --zig /path/to/zig-aarch64-macos-0.15.2/zig \
       --jdk /path/to/jdk/Contents/Home
   ```

4. Prepare Remill from the two release zips. The step checks both zips, installs the macOS package into `private/lifters/remill-mac`, puts the pinned Linux `x86.bc` in place, and points the binary at a per-user semantics link.

   ```bash
   .venv/bin/python tools/macos/setup_macos.py remill --mac-zip /path/to/remill_macos-11_packages.zip \
       --ubuntu-zip /path/to/remill_ubuntu-20.04_packages.zip
   ```

5. Build the pinned SDL3 with `patches/sdl3`, then configure DXVK and build its dxbc-spirv library:

   ```bash
   .venv/bin/python tools/macos/setup_macos.py sdl3
   .venv/bin/python tools/macos/setup_macos.py dxvk
   ```

## Translate and build the game

The translation steps are the developer guide's, run on the Mac. Remill runs directly instead of under `unshare`.

```bash
source tools/env.sh
.venv/bin/python Documentation/scripts/s1_function_map.py
.venv/bin/python tools/s4/rebuild_image.py --jobs 8
.venv/bin/python tools/s4/lift_ir_receipt.py
.venv/bin/python tools/macos/mac_game.py extras
.venv/bin/python tools/s4/mb_edges.py --tag next+allarms --lift-tag next --arms-tag next
.venv/bin/python tools/s3/whole_image/gen_table.py --tag next+allarms \
    --out private/generated/s3/link/next+allarms/function_table_whole.c
.venv/bin/python tools/s7/drm_unwrap.py --companion
.venv/bin/python tools/s7/text_readset.py
.venv/bin/python tools/s8/perf_f80.py build --target aarch64-macos --mode double \
    --out private/generated/macos/objects-double --jobs 8
.venv/bin/python tools/macos/mac_game.py link --variant game
```

`tools/macos/mac_game.py extras` writes the lifted extras' object list, which `rebuild_image.py`'s restore of `Documentation/lifted-extras.json` leaves out and the cross build reads. On the tested Mac the translation took about 40 minutes and the `aarch64-macos` compile about 20 minutes at 10 jobs.

## Build the player and the release

```bash
bash host/macos/build_player_mac.sh
bash host/macos/assemble_release_mac.sh
```

The release is `private/generated/macos/release`. It holds the translated game, so keep it local.

## Install and play

From the release folder, verify your game folder, run the self-test, then play:

```bash
cd private/generated/macos/release
bin/sa2-install --source folder "/path/to/Sonic Adventure 2" --yes
bin/sa2recomp --selftest
bin/sa2recomp --play-res 1280x832
```

The installer's configuration is written to `~/.config/sa2recomp`, and saves and session folders go to `~/.local/share/sa2recomp`. Option+Return toggles full screen.

## Known limits

- **Translation receipt.** 22,292 of the 24,040 folded modules match `Documentation/receipts/lift-ir-v1.json`. The other 1,748 are x87 classification helpers that come out slightly differently, most likely from the LLVM optimizer in the macOS Remill build. They behaved correctly in the tested play, but their equality is not verified. The macOS package's own `x86.bc` calls Darwin's `__fpclassifyl`, which the f80 pass refuses, so the setup uses the pinned Linux `x86.bc`.
- **Renderer.** MoltenVK reports that Metal cannot turn off primitive restart, and it has no depth clip control, so draws are clipped without the depth clamp. No visible problem was seen in the tested scenes.
- **Window size.** The window takes the game configuration's resolution, which can be larger than the screen. Pass `--play-res` with a size that fits. The launcher's display check reads `DISPLAY` and `WAYLAND_DISPLAY`, which macOS does not set.
- **Folders.** The installer and launcher use the XDG folders under your home directory, not `~/Library`.
- **Source tests.** `tools/test_source.py` runs on macOS: 175 cases pass, and 13 fail with 2 errors on assumptions of the Linux test host. Those are the case-insensitive default macOS file system (five case-collision cases), `bwrap`, ELF run paths, an `LD_PRELOAD` shim, and one case that expects the platform name `linux`.
- **Speedrun timer.** The `speedrun-timer` host tweak reads the game's memory through `/proc`, so it publishes nothing on macOS and says so in `launcher.log`.
- **Coverage.** Only the self-test, the menus, and part of one stage have been played. Broad stage and event coverage is the same open work as on the other platforms.
