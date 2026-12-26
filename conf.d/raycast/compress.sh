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
	png | tif | tiff | bmp | heic)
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
	heic) out+=.heic && /usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/heic.js" "$src" "$out" ;;
	pdf) out+=.pdf && compress_pdf "$src" "$out" ;;
	mov | mp4 | m4v | mkv | webm | avi) out+=.mp4 && compress_video "$src" "$out" ;;
	wav | aif | aiff | flac | mp3 | m4a)
		out+=.m4a && ffmpeg -nostdin -v error -y -i "$src" -map 0:a -c:a aac -b:a 128k "$out"
		;;
	*) return 1 ;;
	esac || return 1
	[[ -s $out ]] || return 1

	if (($(size "$out") >= $(size "$src"))); then
		# The original of a photo or video may hold the place where it was taken: never hand it out.
		case $ext in
		jpg | jpeg | heic) ;;
		mov | mp4 | m4v | mkv | webm | avi)
			rm "$out"
			# ffmpeg writes no HEVC to a file named .m4v: that one stays .mp4.
			[[ $ext == m4v ]] || out="$dir/$name"
			ffmpeg -nostdin -v error -y -i "$src" -map 0:V:0 -map '0:a?' -map_metadata:g -1 -map_metadata:s -1 -c copy "$out" || return 1
			;;
		*)
			rm "$out"
			out="$dir/$name"
			cp "$src" "$out" || return 1
			;;
		esac
	fi
	printf '%s\n' "$out"
}

# Drops everything but the picture, its colour profile and its rotation, so an HDR photo becomes a
# normal one. jpegoptim can only keep or drop the EXIF block as a whole, location included, so a
# block with nothing but the rotation goes back in.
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

compress_pdf() {
	local lost
	lost=$(/usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/lossy.js" "$1") || return 1
	# No tool can rewrite a signed file and keep the signature valid.
	[[ $lost != signature ]] || return 1
	# Ghostscript shrinks the pictures. It reads % in the output name as a page number format. Without
	# PDFSTOPONERROR it turns locked and damaged files into blank pages and still exits 0. It garbles
	# the text of many Chinese files, such as those set in PingFang: they look fine but cannot be
	# searched any more.
	[[ -z $lost ]] &&
		gs -q -dNOPAUSE -dBATCH -dSAFER -dPDFSTOPONERROR -sDEVICE=pdfwrite -dPDFSETTINGS=/ebook -sOutputFile="${2//%/%%}" "$1" >/dev/null &&
		/usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/same-text.js" "$1" "$2" >/dev/null &&
		return
	# qpdf saves less, as it only packs the file tighter, but it loses nothing. It exits 3 when it has
	# worked around a defect, which many files have.
	qpdf --object-streams=generate --recompress-flate --compression-level=9 "$1" "$2" || (($? == 3)) || return 1
	/usr/bin/osascript -l JavaScript "${BASH_SOURCE[0]%/*}/same-text.js" "$1" "$2" >/dev/null
}

compress_video() {
	local streams tracks index codec audio=0 maps=(-map 0:V:0)
	streams=$(ffprobe -v error -select_streams V -of default=nw=1 \
		-show_entries stream=index,pix_fmt,view_ids_available:stream_tags=alpha_mode "$1") || return 1
	# Only one picture track goes into the copy. V leaves out cover art. ffprobe lists a track again for
	# every group it belongs to, such as the one of a timecode.
	[[ $(grep '^index=' <<<"$streams" | sort -u | grep -c .) -eq 1 ]] || return 1
	# H.264 has neither transparency nor a second layer. WebM tells its transparency by a tag; HEVC
	# keeps it, or the other eye of a spatial video, in a layer that makes a second view id.
	case $(printf %s "$streams" | tr '[:upper:]' '[:lower:]') in
	*=yuva* | *=ayuv* | *=ya[0-9]* | *=rgba* | *=argb* | *=bgra* | *=abgr* | *=gbrap*) return 1 ;;
	*alpha_mode=1* | *view_ids_available=*,*) return 1 ;;
	esac
	# Without -map only one audio track survives, and recordings may keep microphone and system sound
	# apart. ffmpeg cannot decode the extra spatial track of iPhone videos: that one is left out.
	# Subtitle tracks are left out too: many kinds do not fit in an MP4.
	tracks=$(ffprobe -v error -select_streams a -show_entries stream=index,codec_name -of csv=p=0 "$1") || return 1
	while IFS=, read -r index codec _; do
		[[ -n $index ]] || continue
		audio=$((audio + 1))
		[[ $codec == apple_apac ]] || maps+=(-map "0:$index")
	done < <(sort -t, -k1,1n -u <<<"$tracks")
	((audio == 0 || ${#maps[@]} > 2)) || return 1
	# yuv420p needs even dimensions, which window recordings often lack. The metadata of the file and its
	# tracks holds the place, under a key that depends on the camera and its language, so all of it
	# goes. Chapters keep theirs: that is their title.
	ffmpeg -nostdin -v error -y -i "$1" "${maps[@]}" -map_metadata:g -1 -map_metadata:s -1 -vf 'scale=trunc(iw/2)*2:trunc(ih/2)*2' \
		-c:v libx264 -crf 26 -preset fast -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart "$2"
}

compress_png() {
	# pngquant keeps only the first frame of an animation (acTL chunk), shifts the colours of an HDR
	# picture (cICP chunk with transfer 16 or 18), and exits 99 when 256 colours cannot reach the
	# quality floor: stay lossless then.
	if ! LC_ALL=C grep -qE $'acTL|cICP.[\x10\x12]' "$1" && pngquant --quality 70-95 --speed 3 --force -o "$2" "$1"; then
		oxipng -q -o 2 --strip safe "$2"
	else
		oxipng -q -o 2 --strip safe --out "$2" "$1"
	fi
}

size() { /usr/bin/stat -f %z "$1"; }

human() { awk -v n="$1" 'BEGIN { if (n >= 1e6) printf "%.1f MB", n / 1e6; else printf "%.0f KB", n / 1e3 }'; }
