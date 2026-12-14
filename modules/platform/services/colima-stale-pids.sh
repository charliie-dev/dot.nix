# shellcheck shell=bash
# Lima leaves vz.pid/ha.pid behind when the host agent dies on shutdown. After a reboot the PID
# can be reused by an unrelated process, and Lima then refuses to start ("vz driver is running
# but host agent is not"). Drop pid files whose process is not limactl. Lima names the default
# profile's instance "colima".
for pidfile in "${LIMA_HOME:-$COLIMA_HOME/_lima}"/colima/{vz,ha}.pid; do
  [ -f "$pidfile" ] || continue
  comm=$(/bin/ps -p "$(<"$pidfile")" -o comm= 2>/dev/null)
  case "$comm" in
    # nixpkgs runs it as .limactl-wrapped
    *limactl*) ;;
    *) echo "removing stale $pidfile (pid owner: ${comm:-none})"; rm -f "$pidfile" ;;
  esac
done
