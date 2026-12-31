#!/usr/bin/env bash
# JDrop V5.3.1 · macOS Apple Silicon (arm64) 独立包构建 / 公证
# ---------------------------------------------------------------------------
# 产物：dist/JDrop_V5.3.1.0_macOS_arm64.zip（内含 JDrop_V5.3.1.0.app）
#
# 说明：
#   - `macos/package.py arm64` 是纯 Python 组装，Windows / macOS 均可生成同一份 zip；
#   - 如需代码签名与公证（Apple Developer ID + notarytool），必须在 Apple Silicon Mac
#     原生执行本脚本并设置 SIGN_IDENTITY / NOTARY_PROFILE；
#   - 按既有约定不购买代码签名证书时，可只运行 `python3 macos/package.py arm64`。
# ---------------------------------------------------------------------------
set -euo pipefail

VERSION="5.3.1.0"
NAME="JDrop_V${VERSION}"
ZIP="dist/${NAME}_macOS_arm64.zip"
APP="${NAME}.app"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "[0/5] 依赖齐备检查"
python3 - <<'PY'
from pathlib import Path
from PIL import Image
deps = Path("build/mac/deps")
assert (deps / "python-aarch64.tar.gz").is_file(), "缺少 python-aarch64.tar.gz"
wheels = list((deps / "wheels").glob("*.whl"))
assert any("arm64" in w.name for w in wheels), "缺少 arm64 wheels"
print("deps OK:", len(wheels), "wheels")
PY

echo "[1/5] 组装 arm64 .app 与 ZIP"
python3 macos/package.py arm64
test -f "$ZIP"

echo "[2/5] 包内结构与版本校验"
python3 - <<'PY'
import plistlib, zipfile, sys
z = zipfile.ZipFile("dist/JDrop_V5.3.1.0_macOS_arm64.zip")
assert z.testzip() is None
names = z.namelist()
plist = [n for n in names if n.endswith("Contents/Info.plist")]
assert len(plist) == 1, plist
info = plistlib.loads(z.read(plist[0]))
assert info["CFBundleVersion"] == "5.3.1.0", info["CFBundleVersion"]
assert "mobile_v3.html" in " ".join(names), "缺少手机端 v3 页面"
print("package OK:", info["CFBundleDisplayName"], info["CFBundleVersion"], len(names), "entries")
PY

echo "[3/5] 架构校验（在 macOS 上执行 lipo；非 macOS 跳过）"
if [ "$(uname -s)" = "Darwin" ]; then
  if [ "$(uname -m)" != "arm64" ]; then
    echo "FATAL: 签名/公证必须在 Apple Silicon (arm64) Mac 上原生执行。"
    exit 1
  fi
  python3 -c 'import platform;assert platform.machine()=="arm64"'
  unzip -q -o "$ZIP" -d /tmp/jdrop_mac_verify
  find "/tmp/jdrop_mac_verify/$APP" -name "*.dylib" -o -name "*.so" | while read -r f; do
    INFO="$(lipo -info "$f" 2>/dev/null || true)"
    if echo "$INFO" | grep -q "x86_64"; then
      echo "FATAL: $f 混入 x86_64：$INFO"
      exit 1
    fi
  done
else
  echo "SKIP: 当前非 macOS，跳过本机 lipo 校验（zip 已在 macOS 构建机复核）"
fi

echo "[4/5] 可选签名与公证（需证书；未设置环境变量则跳过）"
if [ -n "${SIGN_IDENTITY:-}" ] && [ -n "${NOTARY_PROFILE:-}" ]; then
  unzip -q -o "$ZIP" -d /tmp/jdrop_mac_sign
  codesign --force --deep --options runtime --timestamp \
    --sign "$SIGN_IDENTITY" "/tmp/jdrop_mac_sign/$APP"
  xcrun notarytool submit "/tmp/jdrop_mac_sign/$APP" \
    --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "/tmp/jdrop_mac_sign/$APP"
  spctl --assess --type execute -vv "/tmp/jdrop_mac_sign/$APP"
else
  echo "SKIP: 未设置 SIGN_IDENTITY / NOTARY_PROFILE（按约定不购证书，保持未签名分发）"
fi

echo "[5/5] 校验和"
shasum -a 256 "$ZIP"
echo "[done] $ZIP"
