#!/usr/bin/env bats
# ci-covers: conf.d/raycast/compress.sh
# ci-platforms: darwin

setup() {
	[ "$(uname -s)" = Darwin ] || skip "the Raycast commands are darwin-only"
	cd "$BATS_TEST_TMPDIR"
	mkdir bin out
}

need() {
	local tool
	for tool; do command -v "$tool" >/dev/null || skip "$tool is not installed"; done
}

picture() { ffmpeg -v error -f lavfi -i testsrc2=size=640x360:rate=5 "${@:2}" "$1"; }

# Runs compress under the bash that Raycast uses and checks that the source stays as it was.
compress() {
	cp "$1" before
	run /bin/bash -c 'source "$1"; compress "$2" out 2>/dev/null' _ \
		"$BATS_TEST_DIRNAME/../../conf.d/raycast/compress.sh" "$1"
	cmp before "$1"
}

@test "a PDF with a percent sign in its name is compressed under the same name" {
	# Like Ghostscript, the stub expands the output name as a printf format.
	cat >bin/gs <<-'EOS'
		#!/bin/bash
		for arg; do
			case $arg in -sOutputFile=*) printf small >"$(printf "${arg#*=}" 1)" ;; esac
		done
	EOS
	chmod +x bin/gs
	PATH="$PWD/bin:$PATH"
	echo "larger than the stub's output" >"100%d off.pdf"

	compress "100%d off.pdf"

	[ "$status" -eq 0 ]
	[ "$output" = "out/100%d off.pdf" ]
	[ "$(cat "$output")" = small ]
}

@test "a damaged PDF is refused instead of compressed into blank pages" {
	need gs
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -dCompressPages=false -sOutputFile=whole.pdf \
		-c '0 1 2000 { 72 exch 3 mod 100 mul 72 add moveto 400 400 lineto stroke } for showpage'
	head -c $(($(wc -c <whole.pdf) / 2)) whole.pdf >half.pdf

	compress whole.pdf
	[ "$status" -eq 0 ]
	compress half.pdf
	[ "$status" -ne 0 ]
}

@test "a JPEG keeps its rotation and colour profile" {
	need ffmpeg jpegoptim
	picture plain.png -frames:v 1
	sips -s format jpeg -s formatOptions 100 -m "/System/Library/ColorSync/Profiles/Display P3.icc" \
		plain.png --out plain.jpg >/dev/null
	# An EXIF block that holds only Orientation = 6 (rotate 90 degrees).
	exif='Exif\0\0MM\0\x2a\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0'
	{ printf "\xff\xd8\xff\xe1\0\x22$exif" && tail -c +3 plain.jpg; } >photo.jpg

	compress photo.jpg

	[ "$status" -eq 0 ]
	[ "$(wc -c <"$output")" -lt "$(wc -c <photo.jpg)" ]
	xxd -p "$output" | tr -d '\n' | grep -q "$(printf "$exif" | xxd -p | tr -d '\n')"
	sips -g profile "$output" | grep -q 'Display P3'
}

@test "a HEIC photo gets smaller and stays HEIC" {
	need ffmpeg
	picture plain.png -frames:v 1
	sips -s format heic -s formatOptions 90 plain.png --out photo.heic >/dev/null

	compress photo.heic

	[ "$output" = out/photo.heic ]
	[ "$(wc -c <"$output")" -lt "$(wc -c <photo.heic)" ]
}

@test "a Retina screenshot keeps its 144 dpi" {
	need ffmpeg pngquant oxipng
	picture shot.png -frames:v 1
	sips -s dpiWidth 144 -s dpiHeight 144 shot.png >/dev/null

	compress shot.png

	[ "$(wc -c <"$output")" -lt "$(wc -c <shot.png)" ]
	sips -g dpiWidth "$output" | grep -q 144
}

@test "an animated PNG keeps its frames" {
	need ffmpeg pngquant oxipng
	picture moving.png -frames:v 5 -f apng

	compress moving.png

	[ "$status" -eq 0 ]
	grep -q acTL "$output"
}

@test "a TIFF with several pages is refused, one with a single page is not" {
	need ffmpeg pngquant oxipng
	picture page.png -frames:v 1
	sips -s format tiff page.png --out page.tif >/dev/null
	tiffutil -cat page.tif page.tif -out pages.tif 2>/dev/null

	compress page.tif
	[ "$status" -eq 0 ]
	compress pages.tif
	[ "$status" -ne 0 ]
}
