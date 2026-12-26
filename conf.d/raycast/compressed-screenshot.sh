#!/bin/bash

# @raycast.schemaVersion 1
# @raycast.title Compressed Screenshot
# @raycast.mode silent
# @raycast.packageName Compress
# @raycast.icon 📸
# @raycast.description 框選截圖，壓縮後才放進剪貼簿

set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$here/compress.sh"

work=$(mktemp -d "${TMPDIR:-/tmp}/raycast-shot.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir "$work/out"
shot="$work/shot.png"

/usr/sbin/screencapture -i "$shot" || true
if [[ ! -s $shot ]]; then
	echo "已取消截圖"
	exit 0
fi

if out=$(compress "$shot" "$work/out" 2>/dev/null) &&
	/usr/bin/osascript -l JavaScript "$here/to-clipboard.js" image "$out"; then
	echo "已複製截圖 $(human "$(size "$shot")") → $(human "$(size "$out")")"
else
	kept="$HOME/Desktop/uncompressed-$(date +%Y%m%d-%H%M%S)-$$.png"
	# macOS may deny Raycast access to the Desktop: keep the only copy where it is then.
	if ! mv "$shot" "$kept"; then
		trap - EXIT
		kept=$shot
	fi
	echo "截圖處理失敗，原圖在 ${kept/#$HOME/~}"
	exit 1
fi
