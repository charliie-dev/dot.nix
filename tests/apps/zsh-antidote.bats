#!/usr/bin/env bats
# ci-covers: modules/apps/zsh/antidote-bundle.nix modules/apps/zsh/plugins.nix
# The no-/tmp and single-loader invariants are eval-time assertions in modules/apps/default.nix.

load "../lib/home-config"

setup_file() {
  require_home_config
  # Build only the loader and its own references (antidote, coreutils, the bundle file), not the
  # whole generated .zshrc, whose closure pulls nix-index and the rest of the profile.
  ANTIDOTE_LOADER=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; pkgs = f.homeConfigurations.\"$(home_config_name)\".pkgs; p = import (f.outPath + \"/modules/apps/zsh/plugins.nix\") { inherit pkgs; inherit (pkgs) lib; }; in pkgs.writeText \"antidote-loader.zsh\" p.initContent.content")
  ZSH_PACKAGE=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; in f.homeConfigurations.\"$(home_config_name)\".config.programs.zsh.package.out")
  HOME_IS_DARWIN=$(nix eval --impure --json --expr \
    "let f = builtins.getFlake \"path:$REPO\"; in f.homeConfigurations.\"$(home_config_name)\".pkgs.stdenv.hostPlatform.isDarwin")
  ZSH_BIN="$ZSH_PACKAGE/bin/zsh"
  GIT_GUARD_DIR="$BATS_FILE_TMPDIR/git-guard-bin"
  mkdir -p "$GIT_GUARD_DIR"
  cat > "$GIT_GUARD_DIR/git" <<'EOF'
#!/bin/sh
# Allow only antidote's local pin reads: `--get antidote.pin` (<2.4) and the single
# `--get-regexp ^antidote\.(pin|tag)$` call that replaced it in antidote 2.4.0.
if [ "$#" -eq 5 ] && [ "$1" = -C ] && [ "$3" = config ] \
  && { { [ "$4" = --get ] && [ "$5" = antidote.pin ]; } \
    || { [ "$4" = --get-regexp ] && [ "$5" = '^antidote\.(pin|tag)$' ]; }; } \
  && [ -n "$ANTIDOTE_TEST_GIT_ROOT" ]; then
  case "$2" in
    "$ANTIDOTE_TEST_GIT_ROOT"/*)
      printf 'allowed-read:%s\n' "$*" >> "${GIT_GUARD_LOG:?}"
      exit 1
      ;;
  esac
fi
printf 'blocked:%s\n' "$*" >> "${GIT_GUARD_LOG:?}"
exit 97
EOF
  chmod 0700 "$GIT_GUARD_DIR/git"
  LOADER_FIXTURE_PATH="$GIT_GUARD_DIR:${ZSH_BIN%/bin/zsh}/bin:/usr/bin:/bin:/usr/sbin:/sbin"
  GIT_CONFIG_NOSYSTEM=1
  GIT_CONFIG_GLOBAL=/dev/null
  GIT_OPTIONAL_LOCKS=0
  export ANTIDOTE_LOADER ZSH_BIN HOME_IS_DARWIN
  export GIT_GUARD_DIR LOADER_FIXTURE_PATH
  export GIT_CONFIG_NOSYSTEM GIT_CONFIG_GLOBAL GIT_OPTIONAL_LOCKS

  # assert_no_network_git passes when no guard log exists, so a guard that is not the first git
  # on the loader PATH would silently disable every no-network assertion. Fail the whole file.
  guard_git=$(env -i PATH="$LOADER_FIXTURE_PATH" "$ZSH_BIN" -fc 'print -r -- $commands[git]')
  if [ "$guard_git" != "$GIT_GUARD_DIR/git" ]; then
    echo "loader fixture PATH resolves git to '$guard_git', not the guard" >&2
    return 1
  fi
  probe_log="$BATS_FILE_TMPDIR/git-probe.log"
  probe_status=0
  env -i GIT_GUARD_LOG="$probe_log" PATH="$LOADER_FIXTURE_PATH" git fetch || probe_status=$?
  if [ "$probe_status" -ne 97 ] || [ "$(cat "$probe_log" 2>/dev/null)" != blocked:fetch ]; then
    echo "git guard did not block 'git fetch' (exit $probe_status)" >&2
    return 1
  fi
}

seed_plugins() {
  local root="$1"
  local repo path name

  while read -r repo path; do
    [ -n "$repo" ] || continue
    name="${path:+${path##*/}}"
    name="${name:-${repo##*/}}"
    mkdir -p "$root/$repo${path:+/$path}"
    cat > "$root/$repo${path:+/$path}/$name.plugin.zsh" <<EOF
print -r -- '$repo${path:+/$path}' >> "\$ANTIDOTE_TEST_LOG"
EOF
  done <<'EOF'
QuarticCat/zsh-smartcache
Aloxaf/fzf-tab
zsh-users/zsh-autosuggestions
zsh-users/zsh-history-substring-search
MichaelAquilina/zsh-you-should-use
mattmc3/zephyr plugins/homebrew
mattmc3/zephyr plugins/macos
EOF

  cat >> "$root/QuarticCat/zsh-smartcache/zsh-smartcache.plugin.zsh" <<'EOF'
smartcache() { return 0 }
EOF
  mkdir -p "$root/romkatv/zsh-defer"
  cat > "$root/romkatv/zsh-defer/zsh-defer.plugin.zsh" <<'EOF'
print -r -- 'romkatv/zsh-defer' >> "$ANTIDOTE_TEST_LOG"
zsh-defer() { "$@" }
EOF
}

write_expected_plugin_log() {
  local output="$1"

  cat > "$output" <<'EOF'
QuarticCat/zsh-smartcache
romkatv/zsh-defer
Aloxaf/fzf-tab
zsh-users/zsh-autosuggestions
zsh-users/zsh-history-substring-search
MichaelAquilina/zsh-you-should-use
EOF
  if [ "$HOME_IS_DARWIN" = true ]; then
    cat >> "$output" <<'EOF'
mattmc3/zephyr/plugins/homebrew
mattmc3/zephyr/plugins/macos
EOF
  fi
}

run_loader_with_xdg_home() {
  local loader="$1"
  local root="$2"
  local home="$3"
  local xdg_cache="$4"
  local log="$5"
  local git_log="${6:-$BATS_TEST_TMPDIR/git-guard.log}"

  mkdir -p "$home" "$xdg_cache"
  env -i \
    HOME="$home" \
    XDG_CACHE_HOME="$xdg_cache" \
    ANTIDOTE_TEST_GIT_ROOT="$root" \
    ANTIDOTE_TEST_LOG="$log" \
    GIT_CONFIG_NOSYSTEM="$GIT_CONFIG_NOSYSTEM" \
    GIT_CONFIG_GLOBAL="$GIT_CONFIG_GLOBAL" \
    GIT_OPTIONAL_LOCKS="$GIT_OPTIONAL_LOCKS" \
    GIT_GUARD_LOG="$git_log" \
    PATH="$LOADER_FIXTURE_PATH" \
    TMPDIR="$BATS_TEST_TMPDIR" \
    "$ZSH_BIN" -f "$loader"
}

assert_no_network_git() {
  local log="$1"
  local unexpected

  [ -f "$log" ] || return 0
  unexpected=$(grep -Ev \
    -e '^allowed-read:-C .+ config --get antidote\.pin$' \
    -e '^allowed-read:-C .+ config --get-regexp \^antidote\\\.\(pin\|tag\)\$$' \
    "$log" || true)
  [ -z "$unexpected" ]
}

zstat_mode() {
  "$ZSH_BIN" -fc '
    zmodload zsh/stat
    local -A info
    zstat -H info -- "$1"
    printf "%o\n" $(( info[mode] & 8#777 ))
  ' zsh "$1"
}

@test "unset ANTIDOTE_HOME uses a private XDG cache static file and exact plugins" {
  loader="$BATS_TEST_TMPDIR/loader.zsh"
  home="$BATS_TEST_TMPDIR/home"
  xdg_cache="$BATS_TEST_TMPDIR/xdg-cache"
  root="$xdg_cache/antidote"
  log="$BATS_TEST_TMPDIR/loaded"
  expected_log="$BATS_TEST_TMPDIR/expected-plugin-log"
  git_log="$BATS_TEST_TMPDIR/git.log"
  {
    # Start from a umask other than the loader's 077 so a missing restore is visible.
    echo 'umask 022'
    echo 'print -r -- "umask-before=$(umask)"'
    cat "$ANTIDOTE_LOADER"
    echo 'print -r -- "antidote-home=$(antidote home)"'
    echo 'print -r -- "umask-after=$(umask)"'
  } > "$loader"
  seed_plugins "$root"
  write_expected_plugin_log "$expected_log"

  run run_loader_with_xdg_home "$loader" "$root" "$home" "$xdg_cache" "$log" "$git_log"
  [ "$status" -eq 0 ]
  printf '%s\n' "$output" | grep -Fxq "antidote-home=$root"
  # The loader tightens umask only while it loads, then restores the caller's.
  before=$(printf '%s\n' "$output" | sed -n 's/^umask-before=//p')
  [ -n "$before" ]
  printf '%s\n' "$output" | grep -Fxq "umask-after=$before"
  errors=$(printf '%s\n' "$output" | grep -Ei 'not found|no such file|smartcache|zsh-defer' || true)
  [ -z "$errors" ]
  static_dir="$root/home-manager"
  static=$(find "$static_dir" -maxdepth 1 -type f -name 'home-manager-*.zsh' -print)
  [ -n "$static" ]
  [ "$(zstat_mode "$static_dir")" = 700 ]
  ! grep -Fq '/tmp/' "$ANTIDOTE_LOADER"
  cmp "$expected_log" "$log"
  assert_no_network_git "$git_log"
}

