#!/usr/bin/env bats
# ci-covers: conf.d/bedrock-api-key/grok_policy.py modules/secrets/doppler.nix

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
  require_home_config
  export TMPDIR="$BATS_TEST_TMPDIR"
}

# 每個 case 前面接上這段:載入 doppler-run.py,把 token、隔離目錄改到暫存區,
# 並記錄交給 doppler 的 argv 與環境。fake_doppler 把 "--" 之後的命令連同 secrets 執行。
PRELUDE=$(
  cat <<'PY'
import contextlib, io, json, os, runpy, subprocess, sys, tempfile
from unittest.mock import patch
ns = runpy.run_path(sys.argv[1])
g = ns["main"].__globals__
root = tempfile.mkdtemp()
TOKEN = "dp.st.SYNTHETIC_" + os.urandom(8).hex()
with open(os.path.join(root, "token"), "w") as handle:
    handle.write(TOKEN)
g["TOKEN_PATH"] = os.path.join(root, "token")
g["RUN_CONFIG_DIR"] = os.path.join(root, "cache", "doppler-run")
SECRETS = {"AZURE_OPENAI_API_KEY": "SYNTHETIC_PROFILE_VALUE", "DOPPLER_PROJECT": "dot-nix",
           "DOPPLER_CONFIG": "dev_personal", "DOPPLER_ENVIRONMENT": "dev"}
calls, real_run = [], subprocess.run
def spy(argv, **kwargs):
    calls.append((argv, kwargs["env"]))
    return real_run(argv, **kwargs)
subprocess.run = spy
def fake_doppler(secrets):
    path = os.path.join(root, "doppler")
    with open(path, "w") as handle:
        handle.write(f"#!{sys.executable} -I\nimport os, sys\n"
                     "command = sys.argv[sys.argv.index('--') + 1:]\n"
                     f"os.execve(command[0], command, {{**os.environ, **{secrets!r}}})\n")
    os.chmod(path, 0o755)
    g["DOPPLER"] = path
def launched(profile, caller):
    captured = []
    with patch.dict(os.environ, caller, clear=True), \
            patch.object(sys, "argv", ["doppler-run", profile, "--", "/bin/true"]), \
            patch.object(os, "execvpe", side_effect=lambda binary, args, env: captured.append(env)):
        g["main"]()
    return captured[0]
def rejected(call, message):
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stderr(stderr):
            call()
    except SystemExit:
        assert stderr.getvalue() == f"doppler-run: {message}\n", stderr.getvalue()
        return
    raise AssertionError("accepted: " + message)
PY
)

launcher_case() {
  local runner script python
  runner="$(build_home_package doppler-run)"
  script="$(grep -o '/nix/store/[^ ]*doppler-run\.py' "$runner/bin/doppler-run" | head -n1)"
  python="$(grep -o '/nix/store/[^:]*python3[^:]*/bin' "$runner/bin/doppler-run" | head -n1)/python3"
  { printf '%s\n' "$PRELUDE"; cat; } >"$BATS_TEST_TMPDIR/case.py"
  "$python" -I "$BATS_TEST_TMPDIR/case.py" "$script" "$@"
}

configured_xdg_config_home() {
  nix eval --raw --impure --expr \
    "let f = builtins.getFlake \"git+file://$REPO\"; in f.homeConfigurations.\"$(home_config_name)\".config.xdg.configHome"
}

@test "fetch gets only the allowlisted environment and pinned argv; caller Doppler data reaches neither side" {
  run launcher_case <<'PY'
fake_doppler({**SECRETS, "CLAUDE_CODE_OAUTH_TOKEN": "SYNTHETIC_UNREQUESTED", "EXTRA_NAME": "x"})
caller = {"PATH": "/usr/bin", "HOME": "/caller", "HTTPS_PROXY": "http://127.0.0.1:9", "SSL_CERT_FILE": "/ca",
          "GODEBUG": "x509sslcertoverrideplatform=1", "DOPPLER_CONFIG_DIR": "/foreign", "DOPPLER_TOKEN": "CALLER",
          "DOPPLER_API_HOST": "http://127.0.0.1:1", "DOPPLER_VERIFY_TLS": "false", "AZURE_OPENAI_API_KEY": "CALLER"}
env = launched("azure-codex", caller)
(argv, fetch_env), = calls
assert fetch_env == {"HOME": g["HOME"], "PATH": "/usr/bin:/bin", "DOPPLER_TOKEN": TOKEN}, fetch_env
pins = argv[:argv.index("--")]
for flag, value in (("--api-host", "https://api.doppler.com"), ("--config-dir", g["RUN_CONFIG_DIR"]),
                    ("--project", "dot-nix"), ("--config", "dev_personal"), ("--only-secrets", "AZURE_OPENAI_API_KEY")):
    assert pins[pins.index(flag) + 1] == value, flag
assert {"--no-verify-tls=false", "--no-fallback", "--no-check-version"} <= set(pins)
assert argv[argv.index("--") + 1:argv.index("--") + 3] == [sys.executable, "-I"]
assert env["AZURE_OPENAI_API_KEY"] == "SYNTHETIC_PROFILE_VALUE"
assert env["DOPPLER_CONFIG_DIR"] == g["RUN_CONFIG_DIR"]
assert not {k for k in env if k.startswith("DOPPLER_")} - {"DOPPLER_CONFIG_DIR"}, env
assert "CLAUDE_CODE_OAUTH_TOKEN" not in env and "EXTRA_NAME" not in env
assert env["HTTPS_PROXY"] == caller["HTTPS_PROXY"], "the agent keeps the caller's transport"
print("fetch-boundary-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = fetch-boundary-ok ]
}

@test "a token issued for another project or config is refused" {
  run launcher_case <<'PY'
for name, value in (("DOPPLER_PROJECT", "other"), ("DOPPLER_CONFIG", "prd"), ("DOPPLER_CONFIG", None)):
    secrets = {k: v for k, v in {**SECRETS, name: value}.items() if v is not None}
    fake_doppler(secrets)
    rejected(lambda: launched("azure-codex", {}), "Doppler source metadata does not match the pinned project and config")
fake_doppler({k: v for k, v in SECRETS.items() if k != "AZURE_OPENAI_API_KEY"})
rejected(lambda: launched("azure-codex", {}), "injected profile data failed validation")
print("metadata-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = metadata-ok ]
}

@test "isolated config directory drops a planted config and refuses a symlink" {
  run launcher_case <<'PY'
ensure, target = g["ensure_run_config_dir"], g["RUN_CONFIG_DIR"]
ensure()
planted = os.path.join(target, ".doppler.yaml")
open(planted, "w").write("scoped:\n  /:\n    api-host: http://127.0.0.1:1\n")
ensure()
assert not os.path.exists(planted), "planted config survived"
login = os.path.join(root, "login")
os.mkdir(login)
open(os.path.join(login, ".doppler.yaml"), "w").write("token")
os.rmdir(target)
os.symlink(login, target)
rejected(ensure, "isolated config directory is unavailable or a symlink")
assert open(os.path.join(login, ".doppler.yaml")).read() == "token", "symlink target was touched"
print("config-dir-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = config-dir-ok ]
}

@test "no ancestor of the launched agent carries DOPPLER_TOKEN" {
  run launcher_case <<'PY'
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(SECRETS).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args): pass
server = HTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
g["API_HOST"] = "http://127.0.0.1:%d" % server.server_address[1]
agent = os.path.join(root, "agent.py")
open(agent, "w").write(r'''
import ctypes, os, struct, sys
needle = b"DOPPLER_TOKEN=" + open(sys.argv[1], "rb").read()
def environ(pid):  # the initial environment, as any same-uid process can read it
    if os.path.isdir("/proc"):
        return open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
    mib, size = (ctypes.c_int * 3)(1, 49, pid), ctypes.c_size_t(1 << 20)  # KERN_PROCARGS2
    buf = ctypes.create_string_buffer(size.value)
    if ctypes.CDLL(None).sysctl(mib, 3, buf, ctypes.byref(size), None, 0):
        raise PermissionError(pid)
    argc = struct.unpack_from("i", buf.raw)[0]
    return [p for p in buf.raw[4:size.value].split(b"\0") if p][1 + argc:]
def parent(pid):
    if os.path.isdir("/proc"):
        return int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
    buf = ctypes.create_string_buffer(136)  # PROC_PIDTBSDINFO; pbi_ppid at offset 16
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(pid, 3, 0, buf, 136) != 136:
        raise PermissionError(pid)
    return struct.unpack_from("I", buf.raw, 16)[0]
pid, seen = os.getppid(), 0
while pid > 1:  # up to the first ancestor this uid (or sandbox) may not inspect
    try:
        if needle in environ(pid):
            sys.exit(3)
        seen, pid = seen + 1, parent(pid)
    except OSError:
        break
sys.exit(4 if needle in environ(os.getpid()) else 0 if seen else 5)
''')
command = [sys.executable, "-I", agent, g["TOKEN_PATH"]]
control = real_run([g["DOPPLER"], "run", "--no-fallback", "--no-check-version", "--api-host", g["API_HOST"], "--config-dir", root,
                    "--project", "dot-nix", "--config", "dev_personal", "--", *command],
                   env={"HOME": root, "DOPPLER_TOKEN": TOKEN})
assert control.returncode == 3, "the walk must see the token in a doppler run parent: %d" % control.returncode
print("positive-control-ok", flush=True)
sys.argv = ["doppler-run", "azure-codex", "--", *command]
g["main"]()
PY
  [ "$status" -eq 0 ]
  [ "$output" = positive-control-ok ]
}

@test "Grok shell policy validation accepts only the exact policy" {
  run launcher_case <<'PY'
exact = g["GROK_SHELL_POLICY"]
assert exact["include_only"][-1] == "TYPESAFE_API_KEY" and "DOPPLER_TOKEN" in exact["exclude"]
g["GROK_CONFIG"] = os.path.join(root, "config.toml")
def write(policy):
    with open(g["GROK_CONFIG"], "w") as handle:
        handle.write("[shell_environment_policy]\n")
        handle.writelines(f"{key} = {json.dumps(value)}\n" for key, value in policy.items())
write(exact)
g["validate_grok_policy"]()
for drift in ({**exact, "extra": True}, {**exact, "ignore_default_excludes": False},
              {**exact, "include_only": exact["include_only"] + ["AWS_PROFILE"]},
              {**exact, "exclude": exact["exclude"][1:]},
              {k: v for k, v in exact.items() if k != "include_only"}):
    write(drift)
    rejected(g["validate_grok_policy"], "Grok shell environment policy has drifted")
print("grok-policy-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = grok-policy-ok ]
}

@test "azure-grok pins GROK_HOME and azure-codex pins CODEX_HOME" {
  run launcher_case "$(configured_xdg_config_home)" <<'PY'
fake_doppler(SECRETS)
g["GROK_CONFIG"] = os.path.join(root, "config.toml")
with open(g["GROK_CONFIG"], "w") as handle:
    handle.write("[shell_environment_policy]\n")
    handle.writelines(f"{key} = {json.dumps(value)}\n" for key, value in g["GROK_SHELL_POLICY"].items())
caller = {"GROK_CONFIG": "x", "GROK_CONFIG_PATH": "x", "GROK_HOME": "x", "CODEX_HOME": "x"}
grok = launched("azure-grok", caller)
assert grok["GROK_HOME"] == sys.argv[2] + "/grok" and "GROK_CONFIG" not in grok and "GROK_CONFIG_PATH" not in grok
assert launched("azure-codex", caller)["CODEX_HOME"] == sys.argv[2] + "/codex"
print("homes-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = homes-ok ]
}

@test "Codex wrapper refuses every caller configuration override" {
  wrapper="$(build_home_package codex-azure)/bin/codex-azure"
  for form in -c -cnotify=true --config --config=notify=true -p -punsafe --profile --profile=unsafe \
    --enable --enable=hooks --disable --disable=hooks; do
    for args in "$form" "-- $form"; do
      # shellcheck disable=SC2086
      run "$wrapper" $args
      [ "$status" -eq 2 ]
      [ "$output" = "codex-azure: caller configuration overrides are not allowed" ]
    done
  done
}

@test "pinned doppler ranks flag over env over config file for api-host and verify-tls" {
  openssl="$(nix build --no-link --print-out-paths --impure --expr \
    "(builtins.getFlake \"git+file://$REPO\").homeConfigurations.\"$(home_config_name)\".pkgs.openssl.bin")/bin/openssl"
  run launcher_case "$openssl" <<'PY'
import ssl, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
hits = []
class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.server.label)
        body = json.dumps(SECRETS).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args): pass
def serve(label, context=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server.label = label
    if context:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return ("https" if context else "http") + "://127.0.0.1:%d" % server.server_address[1]
cert, key = os.path.join(root, "tls-cert"), os.path.join(root, "tls-private")
real_run([sys.argv[2], "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
          "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
          "-keyout", key, "-out", cert], check=True, capture_output=True)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
flag, env_host, file_host, untrusted = serve("flag"), serve("env"), serve("file"), serve("untrusted", context)
def reached(flags, env, config):
    with open(os.path.join(root, ".doppler.yaml"), "w") as handle:
        handle.write("scoped:\n  /:\n" + "".join(f"    {k}: {v}\n" for k, v in config.items()))
    del hits[:]
    real_run([g["DOPPLER"], "run", "--no-fallback", "--no-check-version", "--attempts", "1", "--config-dir", root,
              "--project", "dot-nix", "--config", "dev_personal", *flags, "--", "/usr/bin/true"],
             env={"HOME": root, "DOPPLER_TOKEN": TOKEN, **env}, capture_output=True, timeout=60)
    return hits
assert reached(["--api-host", flag], {"DOPPLER_API_HOST": env_host}, {"api-host": file_host}) == ["flag"]
assert reached([], {"DOPPLER_API_HOST": env_host}, {"api-host": file_host}) == ["env"]
assert reached([], {}, {"api-host": file_host}) == ["file"]
off, at = {"verify-tls": '"false"'}, ["--api-host", untrusted]
assert reached(at, {}, {}) == [], "an untrusted certificate must fail by default"
assert reached(at, {}, off) == ["untrusted"]
assert reached(at, {"DOPPLER_VERIFY_TLS": "true"}, off) == []
assert reached(at, {"DOPPLER_VERIFY_TLS": "false"}, {}) == ["untrusted"]
assert reached([*at, "--no-verify-tls=false"], {"DOPPLER_VERIFY_TLS": "false"}, off) == []
print("precedence-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = precedence-ok ]
}
