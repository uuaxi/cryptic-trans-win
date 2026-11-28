#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Cryptic 翻译助手 · Windows 发行构建（在 Linux + Wine 交叉构建宿主上使用）
#
# 用法：
#   bash build_release_wine.sh <源码目录> <输出目录>
#
# 做的事：
#   1. 复制源码到干净构建目录
#   2. 用 CRYPTIC_SKIP_OCR_HOOKS=1 让 PyInstaller 跳过会 import numpy 的 hook
#      （Wine 的 ucrtbase 缺 crealf，hook 分析进程会直接中止）
#   3. 构建完成后把 OCR 运行时（numpy / onnxruntime / cv2 / rapidocr 及其依赖）
#      原样装配进 _internal，并逐个比对文件数与字节数确保 1:1
#   4. 裁掉与 OCR 无关的大文件（OpenCV 的 ffmpeg 视频 I/O、示例数据、Qt 翻译包）
#   5. 用 NSIS 打安装包
# ---------------------------------------------------------------------------
set -euo pipefail

SRC="${1:?源码目录}"
OUT="${2:?输出目录}"
WINPY="${WINPY:-C:\\Python312\\python.exe}"
SP="$HOME/.wine/drive_c/Python312/Lib/site-packages"
BUILD="$OUT/build"
STASH="$OUT/.pkgstash"

rm -rf "$BUILD" "$STASH"
mkdir -p "$BUILD" "$STASH" "$OUT"
cp -r "$SRC"/. "$BUILD"/
cd "$BUILD"
rm -rf data build dist __pycache__ core/__pycache__ ui/__pycache__ ui/atoms/__pycache__ tests/__pycache__

echo "[1/5] 临时移出 OCR 大包，避免 PyInstaller hook 去 import numpy"
for pkg in numpy numpy.libs onnxruntime cv2 rapidocr_onnxruntime shapely shapely.libs pyclipper tqdm; do
  [ -e "$SP/$pkg" ] && mv "$SP/$pkg" "$STASH/" || true
done

echo "[2/5] PyInstaller 构建主程序"
CRYPTIC_SKIP_OCR_HOOKS=1 PYTHONNOUSERSITE=1 \
  wine "$WINPY" -m PyInstaller Cryptic.spec --noconfirm --clean --log-level WARN

echo "[3/5] 还原并装配 OCR 运行时"
for pkg in "$STASH"/*; do
  [ -e "$pkg" ] && mv "$pkg" "$SP/" || true
done

DIST_DIR="$(find dist -maxdepth 1 -mindepth 1 -type d | head -1)"
INTERNAL="$DIST_DIR/_internal"
for pkg in numpy numpy.libs onnxruntime cv2 rapidocr_onnxruntime shapely shapely.libs pyclipper tqdm; do
  if [ -d "$SP/$pkg" ]; then
    cp -r "$SP/$pkg" "$INTERNAL/"
    a=$(find "$SP/$pkg" -type f | wc -l); b=$(find "$INTERNAL/$pkg" -type f | wc -l)
    s1=$(du -sb "$SP/$pkg" | cut -f1); s2=$(du -sb "$INTERNAL/$pkg" | cut -f1)
    if [ "$a" != "$b" ] || [ "$s1" != "$s2" ]; then
      echo "FATAL: $pkg 装配不完整 ($a/$b files, $s1/$s2 bytes)" >&2; exit 1
    fi
    echo "      $pkg 已装配（$a 个文件，$(du -sh "$INTERNAL/$pkg" | cut -f1)）"
  else
    echo "FATAL: 缺少 OCR 依赖 $pkg" >&2; exit 1
  fi
done

echo "[4/5] 裁剪无关大文件（OpenCV 视频 I/O / 示例数据 / Qt 翻译包）"
rm -f "$INTERNAL"/cv2/opencv_videoio_ffmpeg*_64.dll || true
rm -rf "$INTERNAL"/cv2/data "$INTERNAL"/cv2/gapi "$INTERNAL"/cv2/utils || true
rm -f "$INTERNAL"/cv2/*.pyi "$INTERNAL"/cv2/LICENSE-3RD-PARTY.txt || true
rm -rf "$INTERNAL"/numpy/_core "$INTERNAL"/numpy/tests || true
find "$INTERNAL"/numpy -type d -name tests -prune -exec rm -rf {} + 2>/dev/null || true
rm -f "$INTERNAL"/numpy.libs/libscipy_openblas* || true
rm -rf "$INTERNAL"/PySide6/translations || true

# VC 运行库补到 _internal 根：onnxruntime 的 pyd 需要 MSVCP140，
# 而 PySide6 把它放在子目录里（依赖 add_dll_directory 的时序，不够稳）
for f in MSVCP140.dll MSVCP140_1.dll MSVCP140_2.dll MSVCP140_atomic_wait.dll MSVCP140_codecvt_ids.dll; do
  [ -f "$INTERNAL/PySide6/$f" ] && cp -u "$INTERNAL/PySide6/$f" "$INTERNAL/" || true
done
rm -f "$INTERNAL"/PySide6/opengl32sw.dll || true

cp LICENSE.txt 使用说明.txt "$DIST_DIR"/ 2>/dev/null || true

echo "      装配完成，目录体积：$(du -sh "$DIST_DIR" | cut -f1)"

echo "[5/5] 打 NSIS 安装包"
APPDIR_REAL="$(cd "$DIST_DIR" && pwd)"
ln -sfn "$APPDIR_REAL" "dist/cryptic_package"
NSIS_OUTFILE="$PWD/Cryptic_Translator_1.2.4_Setup.exe"
makensis \
  -DAPPDIR="dist/cryptic_package" \
  -DASSETDIR="$PWD/assets" \
  -DLICENSEFILE="$PWD/LICENSE.txt" \
  -DOUTFILE="$NSIS_OUTFILE" \
  "$SRC/build/Cryptic_installer.nsi"

cp "$NSIS_OUTFILE" "$OUT/Cryptic_Translator_1.2.4_Setup.exe"
echo "完成：$(ls -lh "$OUT"/Cryptic_Translator_1.2.4_Setup.exe | awk '{print $5, $9}')"
