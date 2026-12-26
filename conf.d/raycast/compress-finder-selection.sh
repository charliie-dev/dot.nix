#!/bin/bash

# @raycast.schemaVersion 1
# @raycast.title Compress Finder Selection
# @raycast.mode silent
# @raycast.packageName Compress
# @raycast.icon 🗜️
# @raycast.description 壓縮 Finder 選取的圖片、影片、PDF、音訊，把壓縮後的複本放進剪貼簿

set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$here/compress.sh"
cache="$HOME/Library/Caches/raycast-compress"

selection=$(/usr/bin/osascript "$here/finder-selection.applescript")

mkdir -p "$cache"
# The clipboard points at these files, so they outlive the run and are cleared a week later.
find "$cache" -mindepth 1 -maxdepth 1 -type d -mtime +7 -exec rm -rf {} +
work=$(mktemp -d "$cache/run.XXXXXX")

outputs=()
failed=""
before=0
after=0
n=0
while IFS= read -r file; do
	[[ -n $file ]] || continue
	n=$((n + 1))
	mkdir "$work/$n"
	if [[ -f $file ]] && out=$(compress "$file" "$work/$n" 2>/dev/null); then
		outputs+=("$out")
		before=$((before + $(size "$file")))
		after=$((after + $(size "$out")))
	else
		file=${file%/} # folders come with a trailing slash
		failed+=" ${file##*/}"
	fi
done <<<"$selection"

if ((${#outputs[@]} == 0)); then
	echo "沒有可壓縮的檔案，剪貼簿未變更${failed:+：$failed}"
	exit 1
fi

/usr/bin/osascript -l JavaScript "$here/to-clipboard.js" files "${outputs[@]}"
echo "已複製 ${#outputs[@]} 個檔案 $(human "$before") → $(human "$after")${failed:+；未處理：$failed}"
