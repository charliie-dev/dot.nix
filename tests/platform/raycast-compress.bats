#!/usr/bin/env bats
# ci-covers: conf.d/raycast/compress.sh
# ci-platforms: darwin

setup() {
	[ "$(uname -s)" = Darwin ] || skip "the Raycast commands are darwin-only"
}

@test "a PDF with a percent sign in its name is compressed under the same name" {
	mkdir "$BATS_TEST_TMPDIR/bin" "$BATS_TEST_TMPDIR/out"
	# Like Ghostscript, the stub expands the output name as a printf format.
	cat >"$BATS_TEST_TMPDIR/bin/gs" <<-'EOF'
		#!/bin/bash
		for arg; do
			case $arg in -sOutputFile=*) printf small >"$(printf "${arg#*=}" 1)" ;; esac
		done
	EOF
	chmod +x "$BATS_TEST_TMPDIR/bin/gs"
	src="$BATS_TEST_TMPDIR/100%d off.pdf"
	echo "larger than the stub's output" >"$src"

	PATH="$BATS_TEST_TMPDIR/bin:$PATH"
	source "$BATS_TEST_DIRNAME/../../conf.d/raycast/compress.sh"
	run compress "$src" "$BATS_TEST_TMPDIR/out"

	[ "$status" -eq 0 ]
	[ "$output" = "$BATS_TEST_TMPDIR/out/100%d off.pdf" ]
	[ "$(cat "$output")" = small ]
}
