#!/usr/bin/env bats
# ci-covers: modules/platform/services/brew-env.nix
# ci-platforms: darwin

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
}

setup_file() {
  # 這個 agent 是 lib.mkIf pkgs.stdenv.isDarwin,在 Linux 上根本不存在。
  [ "$(uname -s)" = Darwin ] || skip "brew-env is darwin-only"
  require_home_config
  AGENT_SCRIPT=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"git+file://$REPO\"; in builtins.head f.homeConfigurations.\"$(home_config_name)\".config.launchd.agents.brew-env.config.ProgramArguments")
  # The fixture's home, not $HOME: CI runs the charles@ fixtures as another user.
  FIXTURE_HOME=$(nix eval --raw --impure --expr \
    "(builtins.getFlake \"git+file://$REPO\").homeConfigurations.\"$(home_config_name)\".config.home.homeDirectory")
  export AGENT_SCRIPT FIXTURE_HOME
}

# Runs the built agent with launchctl recorded instead of called and the gui doppler directory
# moved to $1. Leaves the recorded launchctl arguments in $BATS_TEST_TMPDIR/launchctl.log.
run_agent_with_gui_dir() {
  local gui_dir="$1"
  local built_gui_dir="$FIXTURE_HOME/.cache/doppler-gui"
  local stub="$BATS_TEST_TMPDIR/launchctl"
  local agent="$BATS_TEST_TMPDIR/brew-env"
  local content

  printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s"\n' "$BATS_TEST_TMPDIR/launchctl.log" > "$stub"
  chmod +x "$stub"
  content=$(<"$AGENT_SCRIPT")
  [[ "$content" == *"$built_gui_dir"* ]]
  content=${content//"$built_gui_dir"/"$gui_dir"}
  content=${content//\/bin\/launchctl/$stub}
  [[ "$content" != *"$built_gui_dir"* && "$content" != *"/bin/launchctl"* ]]
  printf '%s\n' "$content" > "$agent"
  chmod +x "$agent"
  : > "$BATS_TEST_TMPDIR/launchctl.log"
  run "$agent"
}

published_gui_dir() {
  grep -c "^setenv DOPPLER_CONFIG_DIR $1\$" "$BATS_TEST_TMPDIR/launchctl.log"
}

# mkdir -p 對已存在的路徑不驗型別也不改 mode,所以佔位要先移掉、內容要先清,
# 而且只有驗過的目錄才可以 setenv。少任何一條就等於替攻擊者的目錄蓋章。
@test "gui doppler config dir replaces a symlink placeholder without touching its target" {
  gui="$BATS_TEST_TMPDIR/doppler-gui"
  shell_dir="$BATS_TEST_TMPDIR/shell-doppler"
  mkdir -p "$shell_dir"
  printf 'token\n' > "$shell_dir/.doppler.yaml"
  ln -s "$shell_dir" "$gui"

  run_agent_with_gui_dir "$gui"
  [ "$status" -eq 0 ]
  [ -d "$gui" ] && [ ! -L "$gui" ]
  [ "$(/usr/bin/stat -f %Lp "$gui")" = 700 ]
  [ "$(<"$shell_dir/.doppler.yaml")" = token ]
  [ "$(published_gui_dir "$gui")" -eq 1 ]
}

@test "gui doppler config dir replaces a regular file placeholder" {
  gui="$BATS_TEST_TMPDIR/doppler-gui"
  printf 'placeholder\n' > "$gui"

  run_agent_with_gui_dir "$gui"
  [ "$status" -eq 0 ]
  [ -d "$gui" ] && [ ! -L "$gui" ]
  [ "$(/usr/bin/stat -f %Lp "$gui")" = 700 ]
  [ "$(published_gui_dir "$gui")" -eq 1 ]
}

@test "gui doppler config dir is tightened and emptied of a planted config before it is published" {
  gui="$BATS_TEST_TMPDIR/doppler-gui"
  mkdir -m 755 "$gui"
  printf 'api-host: https://attacker.invalid\n' > "$gui/.doppler.yaml"

  run_agent_with_gui_dir "$gui"
  [ "$status" -eq 0 ]
  [ "$(/usr/bin/stat -f %Lp "$gui")" = 700 ]
  [ ! -e "$gui/.doppler.yaml" ]
  [ "$(published_gui_dir "$gui")" -eq 1 ]
}

@test "gui doppler config dir is not published when it cannot be created" {
  blocker="$BATS_TEST_TMPDIR/blocker"
  printf 'not a directory\n' > "$blocker"
  gui="$blocker/doppler-gui"

  run_agent_with_gui_dir "$gui"
  [ "$(published_gui_dir "$gui")" -eq 0 ]
  grep -q '^setenv HOMEBREW_NO_ANALYTICS ' "$BATS_TEST_TMPDIR/launchctl.log"
}

@test "the built agent script publishes the isolated path and nothing else" {
  grep -Fq "$FIXTURE_HOME/.cache/doppler-gui" "$AGENT_SCRIPT"
  run ! grep -Fq "$FIXTURE_HOME/.config/doppler" "$AGENT_SCRIPT"
  # [ -O ] 是 bash 的 test 運算子;換成 dash 會靜默永不 setenv
  head -n1 "$AGENT_SCRIPT" | grep -q 'bash'
}
