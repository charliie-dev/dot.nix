# shellcheck shell=bash
# Sourced by the Raycast commands in this folder. Raycast finds them once the folder is added by hand
# under Settings > Script Commands.

# Raycast starts scripts without the login shell's PATH.
PATH="$PATH:$HOME/.local/state/nix/profile/bin"

# compress <source> <directory>: prints the path of the compressed copy, never writes to <source>.
compress() {
	local src=$1 dir=$2 name ext out lost
	name=${src##*/}
	ext=$(printf %s "${name##*.}" | tr '[:upper:]' '[:lower:]')
	out="$dir/${name%.*}"
	case $ext in
	png | tif | tiff | bmp | pdf)
		lost=$(/usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/lossy.js" "$src") && [[ -z $lost ]] || return 1
		;;
	esac
	case $ext in
	png) out+=.png && compress_png "$src" "$out" ;;
	tif | tiff | bmp)
		out+=.png
		sips -s format png "$src" --out "$out.tmp.png" >/dev/null && compress_png "$out.tmp.png" "$out" && rm "$out.tmp.png"
		;;
	jpg | jpeg) out+=.jpg && compress_jpeg "$src" "$out" ;;
	heic) out+=.heic && sips -s format heic -s formatOptions 60 "$src" --out "$out" >/dev/null ;;
	pdf)
		out+=.pdf
		# Ghostscript reads % in the output name as a page number format. Without PDFSTOPONERROR it
		# turns locked and damaged files into blank pages and still exits 0.
		gs -q -dNOPAUSE -dBATCH -dSAFER -dPDFSTOPONERROR -sDEVICE=pdfwrite -dPDFSETTINGS=/ebook -sOutputFile="${out//%/%%}" "$src" >/dev/null
		;;
	mov | mp4 | m4v | mkv | webm | avi)
		out+=.mp4
		# yuv420p needs even dimensions, which window recordings often lack. Without -map only one
		# audio track survives, and recordings may keep microphone and system sound apart. Subtitle
		# tracks are left out: many kinds do not fit in an MP4.
		ffmpeg -nostdin -v error -y -i "$src" -map 0:v:0 -map '0:a?' -vf 'scale=trunc(iw/2)*2:trunc(ih/2)*2' \
			-c:v libx264 -crf 26 -preset fast -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart "$out"
		;;
	wav | aif | aiff | flac | mp3 | m4a)
		out+=.m4a && ffmpeg -nostdin -v error -y -i "$src" -vn -c:a aac -b:a 128k "$out"
		;;
	*) return 1 ;;
	esac || return 1
	[[ -s $out ]] || return 1

	# Never hand out the original JPEG: it may hold the place where the photo was taken.
	if [[ $out != *.jpg ]] && (($(size "$out") >= $(size "$src"))); then
		rm "$out"
		out="$dir/$name"
		cp "$src" "$out"
	fi
	printf '%s\n' "$out"
}

# Drops all metadata but the colour profile and the rotation. jpegoptim can only keep or drop the
# EXIF block as a whole, location included, so a block with nothing but the rotation goes back in.
compress_jpeg() {
	local turn
	turn=$(/usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/orientation.js" "$1") || return 1
	# Without --force jpegoptim prints the untouched original when it cannot make it smaller.
	jpegoptim -q --force -m85 --strip-all --keep-icc --stdout "$1" >"$2" || return 1
	((turn > 1)) || return 0
	{
		printf '\xff\xd8\xff\xe1\0\x22Exif\0\0MM\0\x2a\0\0\0\x08'
		printf "\\0\\x01\\x01\\x12\\0\\x03\\0\\0\\0\\x01\\0\\x0$turn\\0\\0\\0\\0\\0\\0"
		tail -c +3 "$2"
	} >"$2.tmp" && mv "$2.tmp" "$2"
}

compress_png() {
	# pngquant keeps only the first frame of an animation (acTL chunk), and exits 99 when 256 colours
	# cannot reach the quality floor: stay lossless then.
	if ! LC_ALL=C grep -q acTL "$1" && pngquant --quality 70-95 --speed 3 --force -o "$2" "$1"; then
		oxipng -q -o 2 --strip safe "$2"
	else
		oxipng -q -o 2 --strip safe --out "$2" "$1"
	fi
}

size() { /usr/bin/stat -f %z "$1"; }

human() { awk -v n="$1" 'BEGIN { if (n >= 1e6) printf "%.1f MB", n / 1e6; else printf "%.0f KB", n / 1e3 }'; }
