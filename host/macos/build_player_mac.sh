#!/bin/bash
# build_player_mac.sh: the SDL_gpu player (sa2_player_gpu) for macOS on Apple Silicon. Experimental
# (docs/macos.md). It follows host/d3d9gpu/build.sh and shader/build_translator.sh with Apple's
# toolchain, without their test tools and without the Linux pins' hash gates on the built files:
# the SDL3 library, the dxbc-spirv archive and DXVK's flags are this Mac's builds of the pinned
# sources, so their hashes are not the pinned Linux files'.
#
#   bash host/macos/build_player_mac.sh
#
# Inputs, from tools/macos/setup_macos.py:
#   private/s5-tools/install-mac-sdl3       the pinned SDL3 with patches/sdl3 (step sdl3)
#   private/s5-tools/src-mac/SDL3-<version> its source tree (the Khronos headers d9g reads)
#   private/s5-tools/build/dxvk-mac         meson's configure of the pinned DXVK and its dxbc-spirv (step dxvk)
# Output: OUT (default private/generated/macos/player): bin/sa2_player_gpu and lib/libSDL3*.dylib.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
D9G=$REPO/host/d3d9gpu
P=$REPO/host/player
OUT=${OUT:-$REPO/private/generated/macos/player}
I=$REPO/private/s5-tools/install-mac
SDLI=$REPO/private/s5-tools/install-mac-sdl3
SDLSRC=$REPO/private/s5-tools/src-mac/SDL3-3.4.16
DXVK=$REPO/private/s5-tools/src/dxvk-3.1.1
CC_JSON=$REPO/private/s5-tools/build/dxvk-mac/compile_commands.json
DXBC_BUILT=$REPO/private/s5-tools/build/dxvk-mac/subprojects/dxbc-spirv/libdxbc_spv.a
PY=${PYTHON:-$REPO/.venv/bin/python}
BREW=${BREW_PREFIX:-/opt/homebrew}
CXX=clang++
export MACOSX_DEPLOYMENT_TARGET=13.0   # also for the translator units, which take DXVK's flags
TARGET=(-target arm64-apple-macos13)
for f in "$SDLI/lib/libSDL3.0.dylib" "$CC_JSON" "$DXBC_BUILT" "$DXVK/src/d3d9/d3d9_shader.cpp"; do
  [ -e "$f" ] || { echo "missing input: $f (tools/macos/setup_macos.py)" >&2; exit 2; }
done

echo "== the install prefix ($I)"
rm -rf "$I"
mkdir -p "$I/include/dxvk/wsi" "$I/lib"
cp -R "$SDLI/include/SDL3" "$I/include/"
cp -R "$DXVK/include/native/directx/." "$I/include/dxvk/"
cp -R "$DXVK/include/native/windows/." "$I/include/dxvk/"
cp "$DXVK"/include/native/wsi/native_{wsi,sdl3,sdl2,glfw}.h "$I/include/dxvk/wsi/"
cp -a "$SDLI"/lib/libSDL3*.dylib "$I/lib/"
cp "$DXBC_BUILT" "$I/lib/libdxbc_spv.a"
ARCHIVE=$I/lib/libdxbc_spv.a

mkdir -p "$OUT/obj" "$OUT/expected-gpu"
OUT=$(cd "$OUT" && pwd)

echo "== expectations (the macOS SDL3's file, version and revision)"
"$PY" - "$I/lib/libSDL3.0.dylib" "$I/include/SDL3" "$OUT/expected-gpu/sa2_host_expectations.h" <<'EOF'
import hashlib, json, re, sys
from pathlib import Path
lib, inc, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(sys.argv[3])
ver = (inc / "SDL_version.h").read_text()
parts = [int(re.search(rf"#define SDL_{k}_VERSION\s+(\d+)", ver).group(1)) for k in ("MAJOR", "MINOR", "MICRO")]
import subprocess
src = '#include <SDL3/SDL_revision.h>\nSA2REV SDL_REVISION\n'
pp = subprocess.run(["clang", "-E", "-P", "-I", str(inc.parent), "-x", "c", "-"], input=src,
                    capture_output=True, text=True, check=True).stdout
lit = pp.split("SA2REV", 1)[1].strip()
rev = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', lit))
out.write_text("#pragma once\nnamespace sa2_host_expected {\n"
               f"inline constexpr char sdl_sha256[] = {json.dumps(hashlib.sha256(lib.read_bytes()).hexdigest())};\n"
               f"inline constexpr int sdl_version = {parts[0] * 1000000 + parts[1] * 1000 + parts[2]};\n"
               f"inline constexpr char sdl_revision[] = {json.dumps(rev)};\n}}\n")
print(out.read_text())
EOF

GEN=$OUT/d3d9gpu-gen
"$PY" "$D9G/gen_com.py" --header "$I/include/dxvk/d3d9.h" --out "$GEN"
KHRONOS=$SDLSRC/src/video/khronos

echo "== the shader translator"
SOUT=$OUT/shader
SOBJ=$SOUT/shader-obj
mkdir -p "$SOBJ"
find "$SOBJ" -maxdepth 1 -type f \( -name '*.o' -o -name '*.d' \) -delete
EXTRACT=("$PY" "$D9G/shader/extract_dxvk_shader.py")
"${EXTRACT[@]}" lower --dxvk "$DXVK" --repo "$REPO" --out "$SOUT/d9g_dxvk_lower.gen.cpp" --record "$SOUT/d9g_dxvk_lower.json"
D3D9FL=(); while IFS= read -r l; do D3D9FL+=("$l"); done < <("${EXTRACT[@]}" flags --compile-commands "$CC_JSON" --source src/d3d9/d3d9_shader.cpp --record "$SOUT/flags.d3d9_shader.json")
DXVKFL=(); while IFS= read -r l; do DXVKFL+=("$l"); done < <("${EXTRACT[@]}" flags --compile-commands "$CC_JSON" --source src/dxvk/dxvk_shader_io.cpp --record "$SOUT/flags.dxvk_shader_io.json")
[ ${#D3D9FL[@]} -gt 5 ] && [ ${#DXVKFL[@]} -gt 5 ] || { echo "no DXVK compile flags" >&2; exit 2; }
INC_DIRS=("$D9G" "$D9G/test" "$P")
INC=("${INC_DIRS[@]/#/-I}")
TUS=(d9g_shader d9g_shader_abi d9g_shader_link d9g_shader_cache d9g_shader_shims d9g_shader_profile d9g_shader_vulkan)
D3D9_UNITS=("$SOUT/d9g_dxvk_lower.gen.cpp" "$DXVK/src/d3d9/d3d9_shader_analysis.cpp" "$DXVK/src/d3d9/d3d9_constant_copy.cpp")
for tu in "${TUS[@]}"; do D3D9_UNITS+=("$D9G/$tu.cpp"); done
UNITS=("${D3D9_UNITS[@]/#/--unit=$SOUT/flags.d3d9_shader.json:}" "--unit=$SOUT/flags.dxvk_shader_io.json:$DXVK/src/dxvk/dxvk_shader_io.cpp")
TRANSLATOR_ID=$("${EXTRACT[@]}" identity --compiler "$(command -v $CXX)" --archive "$ARCHIVE" \
  --repo "$REPO" --dxvk "$DXVK" --out "$SOUT/translator_identity.json" "${UNITS[@]}" "${INC_DIRS[@]/#/--include=}" \
  --extra "$HERE/build_player_mac.sh" --extra "$D9G/shader/extract_dxvk_shader.py")
echo "translator $TRANSLATOR_ID"
DEF=(-DD9G_TRANSLATOR_ID="\"$TRANSLATOR_ID\"")
SECT=(-ffunction-sections -fdata-sections)
compile_d3d9() { "$CXX" "${D3D9FL[@]}" "${SECT[@]}" "${INC[@]}" "${DEF[@]}" -MMD -MF "$SOBJ/$2.d" -c "$1" -o "$SOBJ/$2.o"; }
compile_d3d9 "$SOUT/d9g_dxvk_lower.gen.cpp" dxvk_lower
compile_d3d9 "$DXVK/src/d3d9/d3d9_shader_analysis.cpp" dxvk_d3d9_shader_analysis
compile_d3d9 "$DXVK/src/d3d9/d3d9_constant_copy.cpp" dxvk_d3d9_constant_copy
"$CXX" "${DXVKFL[@]}" "${SECT[@]}" -MMD -MF "$SOBJ/dxvk_shader_io.d" -c "$DXVK/src/dxvk/dxvk_shader_io.cpp" -o "$SOBJ/dxvk_shader_io.o"
for tu in "${TUS[@]}"; do compile_d3d9 "$D9G/$tu.cpp" "$tu"; done
rm -f "$SOUT/libd9g_shader.a"
ar rcs "$SOUT/libd9g_shader.a" "$SOBJ"/*.o

echo "== libsa2_d3d9gpu.a"
FLAGS=("${TARGET[@]}" -std=c++17 -O2 -g -Wall -Wextra -Wno-unused-parameter -I"$GEN" -I"$D9G" -I"$P"
       -I"$I/include/dxvk" -I"$I/include" -I"$BREW/include")
CORE=(d9g_device_draw d9g_draw_state d9g_device d9g_resources d9g_format d9g_clear d9g_report d9g_pipeline
      d9g_sampler d9g_draw d9g_gpu_sdl d9g_entry d9g_props)
DOBJ=$OUT/obj/d9g
mkdir -p "$DOBJ"
find "$DOBJ" -maxdepth 1 -type f \( -name '*.o' -o -name '*.d' \) -delete
DOBJS=()
for tu in "${CORE[@]}"; do
  "$CXX" "${FLAGS[@]}" -I"$KHRONOS" -MMD -MF "$DOBJ/$tu.d" -c "$D9G/$tu.cpp" -o "$DOBJ/$tu.o"
  DOBJS+=("$DOBJ/$tu.o")
done
rm -f "$OUT/libsa2_d3d9gpu.a"
ar rcs "$OUT/libsa2_d3d9gpu.a" "${DOBJS[@]}"

echo "== sa2_player_gpu"
GOBJ=$OUT/obj/sa2_player_gpu
mkdir -p "$GOBJ"
find "$GOBJ" -maxdepth 1 -type f \( -name '*.o' -o -name '*.d' \) -delete
PFLAGS=("${TARGET[@]}" -std=c++17 -O2 -g -Wall -Wextra -Wno-unused-parameter -I"$OUT/expected-gpu" -DSA2_PLAYER_GPU=1
        -I"$REPO/host" -I"$I/include/dxvk" -I"$I/include" -I"$BREW/include")
GOBJS=()
for tu in player input mixer stream sha256 texcodec touch_overlay tweaks; do
  "$CXX" "${PFLAGS[@]}" -MMD -MF "$GOBJ/$tu.d" -c "$P/$tu.cpp" -o "$GOBJ/$tu.o"
  GOBJS+=("$GOBJ/$tu.o")
done
for src in "$P"/tweaks/*.cpp; do
  [ -e "$src" ] || continue
  tu=tweak_$(basename "$src" .cpp)
  "$CXX" "${PFLAGS[@]}" -MMD -MF "$GOBJ/$tu.d" -c "$src" -o "$GOBJ/$tu.o"
  GOBJS+=("$GOBJ/$tu.o")
done
"$CXX" "${FLAGS[@]}" -I"$D9G/test" -DSA2_CLEAR_MATRIX_STATIC -MMD -MF "$GOBJ/clear_matrix.d" \
  -c "$D9G/test/clear_matrix.cpp" -o "$GOBJ/clear_matrix.o"
GOBJS+=("$GOBJ/clear_matrix.o")
mkdir -p "$OUT/bin" "$OUT/lib"
cp -a "$I"/lib/libSDL3*.dylib "$OUT/lib/"
"$CXX" "${TARGET[@]}" -o "$OUT/bin/sa2_player_gpu" "${GOBJS[@]}" "$OUT/libsa2_d3d9gpu.a" "$SOUT/libd9g_shader.a" "$ARCHIVE" \
  -L"$OUT/lib" -Wl,-rpath,@executable_path/../lib -lSDL3 "$BREW/lib/libpng16.a" "$BREW/lib/libzstd.a" -lz -Wl,-dead_strip
echo "MAC_PLAYER_BUILD_OK $OUT/bin/sa2_player_gpu"
