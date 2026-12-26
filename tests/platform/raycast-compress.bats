#!/usr/bin/env bats
# ci-covers: conf.d/raycast/*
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

lost() { osascript -l JavaScript "$BATS_TEST_DIRNAME/../../conf.d/raycast/lossy.js" "$1"; }

# Runs compress under the bash that Raycast uses and checks that the source stays as it was.
compress() {
	cp "$1" before
	run /bin/bash -c 'source "$1"; compress "$2" out 2>/dev/null' _ \
		"$BATS_TEST_DIRNAME/../../conf.d/raycast/compress.sh" "$1"
	cmp before "$1"
}

@test "a PDF with a percent sign in its name is compressed under the same name" {
	icon=/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericDocumentIcon.icns
	sips -Z 512 -s format pdf "$icon" --out "100%d off.pdf" >/dev/null
	sips -Z 16 -s format pdf "$icon" --out small.pdf >/dev/null
	# Like Ghostscript, the stub expands the output name as a printf format.
	cat >bin/gs <<-'EOS'
		#!/bin/bash
		for arg; do
			case $arg in -sOutputFile=*) cp small.pdf "$(printf "${arg#*=}" 1)" ;; esac
		done
	EOS
	chmod +x bin/gs
	PATH="$PWD/bin:$PATH"

	compress "100%d off.pdf"

	[ "$status" -eq 0 ]
	[ "$output" = "out/100%d off.pdf" ]
	cmp small.pdf "$output"
}

@test "damaged and locked PDFs are refused instead of compressed into blank pages" {
	need gs qpdf
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -dCompressPages=false -sOutputFile=whole.pdf \
		-c '0 1 2000 { 72 exch 3 mod 100 mul 72 add moveto 400 400 lineto stroke } for showpage'
	head -c $(($(wc -c <whole.pdf) / 2)) whole.pdf >half.pdf

	compress whole.pdf
	[ "$status" -eq 0 ]
	compress half.pdf
	[ "$status" -ne 0 ]

	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -sUserPassword=user -sOwnerPassword=owner \
		-sOutputFile=locked.pdf whole.pdf
	compress locked.pdf
	[ "$status" -ne 0 ]
}

@test "a JPEG keeps its rotation and colour profile and no other metadata" {
	need ffmpeg jpegoptim
	picture plain.png -frames:v 1
	sips -s format jpeg -s formatOptions 100 -m "/System/Library/ColorSync/Profiles/Display P3.icc" \
		plain.png --out plain.jpg >/dev/null
	# An EXIF block with Make = Cam and Orientation = 6 (rotate 90 degrees).
	{
		printf '\xff\xd8\xff\xe1\0\x2eExif\0\0MM\0\x2a\0\0\0\x08\0\x02'
		printf '\x01\x0f\0\x02\0\0\0\x04Cam\0\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0'
		tail -c +3 plain.jpg
	} >photo.jpg
	grep -q Cam photo.jpg

	compress photo.jpg

	[ "$status" -eq 0 ]
	[ "$(wc -c <"$output")" -lt "$(wc -c <photo.jpg)" ]
	[ "$(osascript -l JavaScript "$BATS_TEST_DIRNAME/../../conf.d/raycast/orientation.js" "$output")" = 6 ]
	sips -g profile "$output" | grep -q 'Display P3'
	[ "$(grep -c Cam "$output")" -eq 0 ]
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

@test "a PDF form keeps its fields" {
	need gs qpdf
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -sOutputFile=form.pdf -c \
		'[ /Rect [72 72 300 100] /Subtype /Widget /FT /Tx /T (name) /ANN pdfmark showpage'

	compress form.pdf

	[ "$status" -eq 0 ]
	[ "$(lost "$output")" = "form fields" ]
}

@test "a PDF with a signature is refused, the signature would no longer be valid" {
	need gs qpdf
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -sOutputFile=signed.pdf -c \
		'[ /Rect [72 72 300 100] /Subtype /Widget /FT /Sig /T (name) /ANN pdfmark showpage'

	compress signed.pdf

	[ "$status" -ne 0 ]
}

@test "a rotated TIFF is refused, it would come out sideways" {
	need ffmpeg pngquant oxipng
	picture photo.png -frames:v 1
	sips -s format tiff photo.png --out upright.tif >/dev/null
	# The Orientation tag, changed from 1 (upright) to 6 (rotate 90 degrees).
	xxd -p upright.tif | tr -d '\n' | sed 's/01120003000000010001/01120003000000010006/' |
		xxd -r -p >rotated.tif

	compress upright.tif
	[ "$status" -eq 0 ]
	compress rotated.tif
	[ "$status" -ne 0 ]
}

@test "a video keeps all its audio tracks" {
	need ffmpeg
	ffmpeg -v error -f lavfi -i testsrc2=size=320x180:rate=5 -f lavfi -i sine=440 -f lavfi -i sine=880 \
		-map 0 -map 1 -map 2 -t 1 recording.mov

	compress recording.mov

	[ "$status" -eq 0 ]
	[ "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$output" | wc -l)" -eq 2 ]
}

@test "a PDF keeps its attached file" {
	need gs qpdf
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -sOutputFile=invoice.pdf -c \
		'[ /_objdef {fs} /type /stream /OBJ pdfmark [ {fs} (data) /PUT pdfmark
		[ {fs} << /Type /EmbeddedFile >> /PUT pdfmark [ {fs} /CLOSE pdfmark
		[ /Name (a.xml) /FS << /Type /Filespec /F (a.xml) /EF << /F {fs} >> >> /EMBED pdfmark showpage'

	compress invoice.pdf

	[ "$status" -eq 0 ]
	[ "$(lost "$output")" = attachments ]
}

@test "a HEIC with several images is refused" {
	need ffmpeg
	picture photo.png -frames:v 1
	osascript -l JavaScript - photo.png several.heic <<-'EOS'
		ObjC.import("ImageIO");
		function run([from, to]) {
		  const file = (path) => $.NSURL.fileURLWithPath(path);
		  const source = $.CGImageSourceCreateWithURL(file(from), $());
		  const target = $.CGImageDestinationCreateWithURL(file(to), $("public.heic"), 2, $());
		  for (let i = 0; i < 2; i++) $.CGImageDestinationAddImageFromSource(target, source, 0, $());
		  if (!$.CGImageDestinationFinalize(target)) throw new Error("no HEIC written");
		}
	EOS

	compress several.heic

	[ "$status" -ne 0 ]
}

@test "a video with transparency is refused, it would come out opaque" {
	need ffmpeg
	clear='color=red@0.0:size=320x180:rate=5'
	ffmpeg -v error -f lavfi -i "$clear,format=yuva444p10le" -t 1 -c:v prores_ks -profile:v 4444 prores.mov
	ffmpeg -v error -f lavfi -i "$clear,format=yuva420p" -t 1 -c:v libvpx-vp9 vp9.webm
	ffmpeg -v error -f lavfi -i "$clear,format=bgra" -t 1 -c:v hevc_videotoolbox -alpha_quality 0.8 \
		-tag:v hvc1 hevc.mov

	for video in prores.mov vp9.webm hevc.mov; do
		compress "$video"
		[ "$status" -ne 0 ]
	done
}

@test "a video with a spatial audio track is compressed without that track" {
	need ffmpeg
	ffmpeg -v error -f lavfi -i sine=sample_rate=48000 -t 1 -ac 2 sound.wav
	afconvert -f mp4f -d apac sound.wav spatial.mp4
	ffmpeg -v error -f lavfi -i testsrc2=size=320x180:rate=5 -i sound.wav -i spatial.mp4 \
		-map 0 -map 1 -map 1 -map 2 -t 1 -c:a aac -c:a:2 copy iphone.mov

	compress iphone.mov

	[ "$status" -eq 0 ]
	[ "$(ffprobe -v error -select_streams a -show_entries stream=codec_name -of csv=p=0 "$output" | xargs)" = "aac aac" ]
}

@test "an HDR photo in HEIC stays HDR" {
	need ffmpeg
	picture photo.png -frames:v 1
	cat >gainmap.js <<-'EOS'
		ObjC.import("ImageIO");
		const file = (path) => $.NSURL.fileURLWithPath(path);
		const kind = $("kCGImageAuxiliaryDataTypeHDRGainMap");
		function run([from, to]) {
		  const source = $.CGImageSourceCreateWithURL(file(from), $());
		  if (!to) {
		    const map = ObjC.castRefToObject($.CGImageSourceCopyAuxiliaryDataInfoAtIndex(source, 0, kind));
		    return map.isNil() ? "none" : "HDR";
		  }
		  const target = $.CGImageDestinationCreateWithURL(file(to), $("public.heic"), 1, $());
		  const quality = { kCGImageDestinationLossyCompressionQuality: 0.95 };
		  $.CGImageDestinationAddImageFromSource(target, source, 0, $(quality));
		  const map = {
		    kCGImageAuxiliaryDataInfoData: $.NSMutableData.dataWithLength(320 * 180),
		    kCGImageAuxiliaryDataInfoDataDescription: { Width: 320, Height: 180, BytesPerRow: 320, PixelFormat: 0x4c303038 },
		  };
		  $.CGImageDestinationAddAuxiliaryDataInfo(target, kind, $(map));
		  if (!$.CGImageDestinationFinalize(target)) throw new Error("no HEIC written");
		}
	EOS
	osascript -l JavaScript gainmap.js photo.png photo.heic
	[ "$(osascript -l JavaScript gainmap.js photo.heic)" = HDR ]

	compress photo.heic

	[ "$status" -eq 0 ]
	[ "$(osascript -l JavaScript gainmap.js "$output")" = HDR ]
}

@test "a Chinese PDF keeps its text" {
	need gs qpdf
	licence=/Library/Documentation/License.lpdf/Contents/Resources/zh_TW.lproj/License.pdf
	[ -f "$licence" ] || skip "this macOS has no Chinese licence PDF"
	cp "$licence" licence.pdf

	compress licence.pdf

	[ "$status" -eq 0 ]
	osascript -l JavaScript "$BATS_TEST_DIRNAME/../../conf.d/raycast/same-text.js" licence.pdf "$output"
}

@test "an audio file keeps all its tracks" {
	need ffmpeg
	ffmpeg -v error -f lavfi -i sine=440 -f lavfi -i sine=880 -map 0 -map 1 -t 1 -c:a alac two.m4a

	compress two.m4a

	[ "$status" -eq 0 ]
	[ "$(ffprobe -v error -show_entries stream=codec_type -of csv=p=0 "$output" | grep -c audio)" -eq 2 ]
}

@test "a HEIC photo loses its location" {
	need ffmpeg
	picture photo.png -frames:v 1
	cat >place.js <<-'EOS'
		ObjC.import("ImageIO");
		const file = (path) => $.NSURL.fileURLWithPath(path);
		function run([from, to]) {
		  const source = $.CGImageSourceCreateWithURL(file(from), $());
		  if (!to) {
		    const all = ObjC.castRefToObject($.CGImageSourceCopyPropertiesAtIndex(source, 0, $()));
		    return ["{GPS}", "{IPTC}"].filter((key) => !all.objectForKey(key).isNil()).join();
		  }
		  const target = $.CGImageDestinationCreateWithURL(file(to), $("public.heic"), 1, $());
		  const place = { "{GPS}": { Latitude: 25, LatitudeRef: "N" }, "{IPTC}": { City: "Taipei" } };
		  $.CGImageDestinationAddImageFromSource(target, source, 0, $(place));
		  if (!$.CGImageDestinationFinalize(target)) throw new Error("no HEIC written");
		}
	EOS
	osascript -l JavaScript place.js photo.png photo.heic
	[ "$(osascript -l JavaScript place.js photo.heic)" = "{GPS},{IPTC}" ]

	compress photo.heic

	[ "$status" -eq 0 ]
	[ "$(osascript -l JavaScript place.js "$output")" = "" ]
}

@test "a video loses its location, also when it cannot get smaller" {
	need ffmpeg
	picture large.mp4 -t 1 -c:v libx264 -crf 1 -metadata location=+25.0330+121.5654/
	picture small.mp4 -t 1 -c:v libx264 -crf 45 -metadata location=+25.0330+121.5654/
	picture track.mkv -t 1 -c:v libx264 -crf 45 -metadata:s:v location=+25.0330+121.5654/

	for video in large.mp4 small.mp4 track.mkv; do
		ffprobe -v error -show_entries format_tags:stream_tags "$video" | grep -qi location
		compress "$video"
		[ "$status" -eq 0 ]
		[ "$(ffprobe -v error -show_entries format_tags:stream_tags "$output" | grep -ci location)" -eq 0 ]
	done
}

# hidden_form <entries> <file>: writes a PDF with a form of which nothing is on a page.
hidden_form() {
	gs -q -dNOPAUSE -dBATCH -sDEVICE=pdfwrite -sOutputFile=page.pdf -c showpage
	qpdf --qdf --object-streams=disable page.pdf plain.pdf
	LC_ALL=C sed "s|/Type /Catalog|/AcroForm << $1 >> /Type /Catalog|" plain.pdf | fix-qdf >"$2"
}

@test "a PDF with a signature that is not on a page is refused" {
	need gs qpdf
	hidden_form '/Fields [ << /T (group) /Kids [ << /FT /Sig /T (name) >> ] >> ]' signed.pdf

	compress plain.pdf
	[ "$status" -eq 0 ]
	compress signed.pdf
	[ "$status" -ne 0 ]
}

@test "a PDF keeps a form that is not on a page" {
	need gs qpdf
	hidden_form '/Fields [ << /FT /Tx /T (name) >> ]' field.pdf
	hidden_form '/Fields [ ] /XFA [ (template) (data) ]' xfa.pdf

	for form in field.pdf xfa.pdf; do
		compress "$form"
		[ "$status" -eq 0 ]
		[ "$(lost "$output")" = "form fields" ]
	done
}

@test "a PDF that qpdf only warns about is compressed" {
	need gs qpdf
	folder=/System/Library/ProductDocuments/RegulatoryCertifications
	name=RegulatoryCertification-A3112-J604-VNM
	[ -f "$folder/$name.lpdf/Contents/Resources/en.lproj/$name.pdf" ] || skip "this macOS lacks the PDF"
	cp "$folder/$name.lpdf/Contents/Resources/en.lproj/$name.pdf" .

	compress "$name.pdf"

	[ "$status" -eq 0 ]
}

@test "an HDR PNG stays HDR" {
	need ffmpeg pngquant oxipng
	picture hdr.png -frames:v 1 \
		-vf format=rgb48be,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=gbr
	grep -q cICP hdr.png

	compress hdr.png

	[ "$status" -eq 0 ]
	grep -q cICP "$output"
}

@test "an HEVC video named .m4v that cannot get smaller is not refused" {
	need ffmpeg
	picture small.m4v -t 1 -c:v hevc_videotoolbox -b:v 60k -tag:v hvc1 -f mp4

	compress small.m4v

	[ "$status" -eq 0 ]
	[ "$(ffprobe -v error -show_entries stream=codec_name -of csv=p=0 "$output")" = hevc ]
}

@test "a video with two picture tracks is refused, one would be gone" {
	need ffmpeg
	picture two.mov -f lavfi -i testsrc=size=320x180:rate=5 -map 0 -map 1 -t 1

	compress two.mov

	[ "$status" -ne 0 ]
}

@test "a video with a timecode is compressed, though ffprobe lists its tracks twice" {
	need ffmpeg
	picture camera.mov -t 1 -c:v libx264 -crf 1 -timecode 01:00:00:00

	compress camera.mov

	[ "$status" -eq 0 ]
}

@test "a video keeps its chapters" {
	need ffmpeg
	printf ';FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/10\nSTART=0\nEND=10\ntitle=Intro\n' >chapters.txt
	picture talk.mp4 -i chapters.txt -map 0 -map_metadata 1 -t 1 -c:v libx264 -crf 1

	compress talk.mp4

	[ "$status" -eq 0 ]
	[ "$(ffprobe -v error -show_entries chapter_tags=title -of csv=p=0 "$output")" = Intro ]
}

@test "a video whose audio tracks cannot be read is refused, not silenced" {
	need ffmpeg
	ffmpeg -v error -f lavfi -i testsrc2=size=320x180:rate=5 -f lavfi -i sine -t 1 talk.mov
	cat >bin/ffprobe <<-EOS
		#!/bin/bash
		case " \$* " in *" -select_streams a "*) exit 1 ;; esac
		exec "$(command -v ffprobe)" "\$@"
	EOS
	chmod +x bin/ffprobe
	PATH="$PWD/bin:$PATH"

	compress talk.mov

	[ "$status" -ne 0 ]
}

@test "a copy that cannot be written is not reported as compressed" {
	need pngquant oxipng
	icon=/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericDocumentIcon.icns
	sips -Z 16 -s format png "$icon" --out icon.png >/dev/null
	oxipng -q -o max --strip all icon.png
	cat >bin/cp <<-'EOS'
		#!/bin/bash
		case ${!#} in out/*) exit 1 ;; esac
		exec /bin/cp "$@"
	EOS
	chmod +x bin/cp
	PATH="$PWD/bin:$PATH"

	compress icon.png

	[ "$status" -ne 0 ]
}
