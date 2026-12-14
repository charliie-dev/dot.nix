#!/usr/bin/env bats
# ci-covers: conf.d/bedrock-api-key/* modules/apps/zsh/functions.nix modules/secrets/doppler.nix tests/lib/bedrock_*.py

load "../lib/home-config"

setup_file() {
  TEST_PYTHON_ROOT=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"git+file://$REPO\"; p = import f.inputs.nixpkgs { system = builtins.currentSystem; }; in p.python3.withPackages (ps: [ ps.tomlkit ])")
  export TEST_PYTHON="$TEST_PYTHON_ROOT/bin/python3"
}

setup() {
  bats_require_minimum_version 1.5.0
  require_home_config
  export TMPDIR="$BATS_TEST_TMPDIR"
}

secrets_enabled() {
  nix eval --json --file "$REPO/hosts.nix" --apply \
    "h: let chosen = h.\"$(home_config_name)\"; base = if chosen ? sharedConfig then h.\${chosen.sharedConfig} else {}; host = base // chosen; in host.enableSecrets or false"
}

@test "dispatch and Bedrock packages follow enableSecrets on every non-NVIDIA host" {
  # functions.nix and doppler.nix each take enableSecrets; a broken wiring would
  # silently drop the claude-bedrock dispatch on one side only. Evaluation warnings go to
  # stderr; mixed into $output they would break the comparison.
  run --separate-stderr nix eval --json --impure --expr "
    let
      f = builtins.getFlake \"git+file://$REPO\";
      registry = import $REPO/hosts.nix;
      lib = f.inputs.nixpkgs.lib;
      names = builtins.filter (name: !(registry.\${name}.nvidiaGpu or false)) (builtins.attrNames registry);
      check = name:
        let
          selected = registry.\${name};
          enabled = ((if selected ? sharedConfig then registry.\${selected.sharedConfig} else {}) // selected).enableSecrets or false;
          config = f.homeConfigurations.\${name}.config;
        in (lib.hasInfix \"command claude-bedrock\" config.programs.zsh.siteFunctions.claude) == enabled
          && (builtins.elem \"claude-bedrock\" (map (p: p.name or \"\") config.home.packages)) == enabled;
    in builtins.all check names"
  [ "$status" -eq 0 ] || { printf '%s\n' "$stderr" >&2; false; }
  [ "$output" = true ] || { printf 'output=%s\nstderr=%s\n' "$output" "$stderr" >&2; false; }
}

@test "generated Claude functions keep arguments DNT, cc trust rule and boolean states" {
  enabled=$(secrets_enabled)
  fixture="$BATS_TEST_TMPDIR/dispatch"
  mkdir -p "$fixture/bin" "$fixture/claude" "$fixture/work" "$fixture/repo/.claude" "$fixture/local/.claude" "$fixture/mcp/sub"
  printf '{"projects":{}}\n' > "$fixture/claude/.claude.json"
  printf '{}\n' > "$fixture/repo/.claude/settings.json"
  printf '{}\n' > "$fixture/local/.claude/settings.local.json"
  printf '{}\n' > "$fixture/mcp/.mcp.json"
  nix eval --json --impure --expr \
    "let f = builtins.getFlake \"git+file://$REPO\"; z = f.homeConfigurations.\"$(home_config_name)\".config.programs.zsh.siteFunctions; in { inherit (z) claude cc _cct_current _cct_enabled; cct = z.claude-code-toggle; }" > "$fixture/functions.json"
  "$TEST_PYTHON" - "$fixture" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
functions = json.loads((root / "functions.json").read_text())
(root / "functions.zsh").write_text("\n".join(f"function {name}() {{\n{body}\n}}" for name, body in functions.items()))
for name in ("claude", "claude-bedrock"):
    path = root / "bin" / name
    path.write_text('#!/bin/sh\nprintf "%s|%s|%s|%s|%s\\n" "' + name + '" "${DO_NOT_TRACK-unset}" "$#" "$1" "$2" >> "$CALL_LOG"\n')
    path.chmod(0o700)
PY
  cat > "$fixture/dispatch-test.zsh" <<'ZSH'
set -e
root=$1
source "$root/functions.zsh"
trusted() { jq -e --arg p "$1" '.projects[$p].hasTrustDialogAccepted == true' "$CLAUDE_CONFIG_DIR/.claude.json" >/dev/null; }
cd "$root/work"
cct bedrock >/dev/null
claude "two words"
if trusted "$PWD"; then exit 9; fi
cc "cc words"
trusted "$PWD"
for dir in repo local mcp/sub; do
  cd "$root/$dir"
  [[ "$(cc "untrusted $dir" 2>&1 >/dev/null)" == "cc: not pre-trusting $PWD because "* ]]
  if trusted "$PWD"; then exit 9; fi
done
cct azure >/dev/null
claude "azure words"
unset CLAUDE_CODE_USE_FOUNDRY
for value in true $' YES\n' off '' $'\xc2\xa0true' maybe; do
  CLAUDE_CODE_USE_BEDROCK=$value
  export CLAUDE_CODE_USE_BEDROCK
  rc=0
  claude "state" 2>"$root/stderr" || rc=$?
  print -r -- "status=$rc stderr=$(wc -c < "$root/stderr" | tr -d ' ')" >> "$CALL_LOG"
done
ZSH
  run env -i HOME="$fixture" PATH="$fixture/bin:$PATH" LC_ALL=C TMPDIR="$TMPDIR" \
    CLAUDE_CONFIG_DIR="$fixture/claude" DO_NOT_TRACK=1 CALL_LOG="$fixture/calls" \
    zsh -df "$fixture/dispatch-test.zsh" "$fixture"
  if [ "$status" -ne 0 ]; then printf '%s\n' "$output" >&2; fi
  [ "$status" -eq 0 ]
  run "$TEST_PYTHON" - "$fixture/calls" "$enabled" <<'PY'
import json, sys
from pathlib import Path
enabled = json.loads(sys.argv[2])
tools = "|2|--allowedTools=Grep,Glob|"
plain, bedrock = "claude|1" + tools, ("claude-bedrock|1" if enabled else "claude|1") + tools
ok = "status=0 stderr=0"
# truthy -> launcher; empty/falsy -> plain claude; unrecognised -> refused with a message
lines = Path(sys.argv[1]).read_text().splitlines()
expected = [bedrock + "two words", bedrock + "cc words"]
expected += [bedrock + f"untrusted {d}" for d in ("repo", "local", "mcp/sub")]
expected += [plain + "azure words"]
expected += [bedrock + "state", ok, bedrock + "state", ok, plain + "state", ok, plain + "state", ok]
assert lines[: len(expected)] == expected, lines
tail = lines[len(expected):]
if enabled:
    assert len(tail) == 2 and all(line.startswith("status=2 stderr=") and line != "status=2 stderr=0" for line in tail), tail
else:
    assert tail == [plain + "state", ok] * 2, tail
print("dispatch-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = dispatch-ok ]
}

@test "Bedrock Doppler profiles select one key and remove bootstrap data" {
  enabled=$(secrets_enabled)
  runner=$(build_home_package doppler-run)
  run "$TEST_PYTHON" - "$runner/bin/doppler-run" "$enabled" <<'PY'
import contextlib, io, os, re, runpy, sys
from pathlib import Path
from unittest.mock import patch
script = re.search(r"exec python3 -I (/nix/store/\S+doppler-run\.py)", Path(sys.argv[1]).read_text()).group(1)
ns = runpy.run_path(script)
enabled = sys.argv[2] == "true"
profiles = ("bedrock-grok-token", "bedrock-claude")
assert all((p in ns["PROFILES"]) == enabled for p in profiles)
assert ("AWS_BEARER_TOKEN_BEDROCK" in ns["SENSITIVE"]) == enabled
if enabled:
    base = {"DOPPLER_TOKEN": "SYNTHETIC_BOOTSTRAP", "DOPPLER_PROJECT": "dot-nix", "DOPPLER_CONFIG": "dev_personal", "DOPPLER_ENVIRONMENT": "dev", "AWS_BEARER_TOKEN_BEDROCK": "SYNTHETIC_KEY"}
    for profile in profiles:
        argv = ns["bootstrap_argv"](profile, ["/bin/true"])
        assert "--no-fallback" in argv
        assert argv.count("--only-secrets") == 1
        assert argv[argv.index("--only-secrets") + 1] == "AWS_BEARER_TOKEN_BEDROCK"
        captured = []
        with patch.dict(os.environ, base, clear=True), patch.object(os, "execvpe", side_effect=lambda binary, args, env: captured.append(env)):
            ns["launch"](profile, ["/bin/true"])
        assert set(captured[0]) == {"AWS_BEARER_TOKEN_BEDROCK", "DOPPLER_CONFIG_DIR"}
        assert captured[0]["AWS_BEARER_TOKEN_BEDROCK"] == "SYNTHETIC_KEY"
        for value in (None, "", "key\n"):
            invalid = dict(base)
            invalid.pop("AWS_BEARER_TOKEN_BEDROCK")
            if value is not None:
                invalid["AWS_BEARER_TOKEN_BEDROCK"] = value
            with patch.dict(os.environ, invalid, clear=True), contextlib.redirect_stderr(io.StringIO()):
                try:
                    ns["launch"](profile, ["/bin/true"])
                except SystemExit:
                    continue
                raise AssertionError("invalid key accepted")
print("profiles-ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = profiles-ok ]
}

@test "built runtime.json loads through the real launcher and admin loaders" {
  enabled=$(secrets_enabled)
  if [ "$enabled" = true ]; then
    # Building the manifest evaluates runtime.nix, whose assertions cover the
    # neutralised overlay keys and the absence of credential-like values.
    package=$(build_home_package bedrock-build-manifest)
    manifest=$("$package/bin/bedrock-build-manifest")
    run "$TEST_PYTHON" - "$manifest" <<'PY'
import importlib.util, json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
claude = load("bedrock_claude_store", manifest["claude_script"])
runtime = claude.load_runtime(manifest["runtime_config"])
overlay = json.loads(Path(manifest["claude_overlay"]).read_text())
assert overlay["env"] == runtime["claude_env"]
assert {overlay[k] for k in ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport")} == {""}
for name in ("empty_aws_config", "empty_aws_credentials"):
    assert Path(manifest[name]).read_bytes() == b""
load("bedrock_key_admin_store", manifest["key_admin_script"]).load_runtime(manifest["key_admin_runtime"])
print("manifest-ok")
PY
    [ "$status" -eq 0 ]
    [ "$output" = manifest-ok ]
  else
    run nix eval --json --impure --expr \
      "let f = builtins.getFlake \"git+file://$REPO\"; c = f.homeConfigurations.\"$(home_config_name)\".config.xdg.configFile; in !(builtins.hasAttr \"bedrock-api-key/build-manifest.json\" c) && !(builtins.hasAttr \"claude/bedrock-settings.json\" c)"
    [ "$status" -eq 0 ]
    [ "$output" = true ]
  fi
}

@test "offline Python contracts cover Grok Claude and Doppler administration" {
  for script in bedrock_grok.py bedrock_claude.py bedrock_key_admin.py bedrock_verify.py bedrock_process.py; do
    run "$TEST_PYTHON" -I -W error::ResourceWarning "$REPO/tests/lib/$script"
    if [ "$status" -ne 0 ]; then
      printf '%s\n' "$output" >&2
    fi
    [ "$status" -eq 0 ]
    [[ "$output" == *"Ran "*" tests"* ]]
    [[ "$output" != *"skipped="* ]]
  done
}
