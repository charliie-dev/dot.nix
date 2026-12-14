#!/usr/bin/env bats
# ci-covers: modules/platform/services/colima.nix modules/platform/services/colima-stale-pids.sh
# ci-platforms: darwin
# Runs the stale-pid cleanup straight from the repo. Building the agent script would pull
# colima's runtime closure (qemu, lima) only to strip its exec line again.

setup() {
  [ "$(uname -s)" = Darwin ] || skip "colima is darwin-only"
  CLEANUP="$BATS_TEST_DIRNAME/../../modules/platform/services/colima-stale-pids.sh"
}

teardown() {
  [ -z "${LIMACTL_PID:-}" ] || kill "$LIMACTL_PID" 2>/dev/null || true
}

@test "stale pid files owned by non-limactl processes are removed" {
  dir="$BATS_TEST_TMPDIR/home/_lima/colima"
  mkdir -p "$dir"
  echo 1 >"$dir/vz.pid"      # launchd:PID 被重用
  echo 999999 >"$dir/ha.pid" # 不存在的 process
  COLIMA_HOME="$BATS_TEST_TMPDIR/home" bash "$CLEANUP"
  [ ! -e "$dir/vz.pid" ]
  [ ! -e "$dir/ha.pid" ]
}

@test "pid files owned by limactl are kept" {
  # 用名稱含 limactl 的 process 模擬 nixpkgs 的 .limactl-wrapped
  ln -s /bin/sleep "$BATS_TEST_TMPDIR/.limactl-wrapped"
  # 關掉 fd 3,否則背景 process 會讓 bats 等它結束;失敗時由 teardown 收掉
  "$BATS_TEST_TMPDIR/.limactl-wrapped" 30 3>&- &
  LIMACTL_PID=$!
  dir="$BATS_TEST_TMPDIR/lima/colima"
  mkdir -p "$dir"
  echo "$LIMACTL_PID" >"$dir/vz.pid"
  LIMA_HOME="$BATS_TEST_TMPDIR/lima" bash "$CLEANUP"
  [ -e "$dir/vz.pid" ]
}
