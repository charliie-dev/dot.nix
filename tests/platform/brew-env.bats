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

# 「不可以發布 shell 端目錄」由 brew-env.nix 的 eval assertion 檢查。這裡只測 sandbox 裡的
# agent 能在 ~/.cache 做的兩件事:換成 symlink、放一份 .doppler.yaml。
@test "gui doppler config dir drops a symlink placeholder and a planted config before publishing" {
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

  printf 'api-host: https://attacker.invalid\n' > "$gui/.doppler.yaml"
  run_agent_with_gui_dir "$gui"
  [ "$status" -eq 0 ]
  [ ! -e "$gui/.doppler.yaml" ]
  [ "$(published_gui_dir "$gui")" -eq 1 ]
}
