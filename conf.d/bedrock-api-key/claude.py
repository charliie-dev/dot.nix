"""USER-RUN Claude preflight and launch; importing this module reads no settings.

Region, model pins and the overlay env come from runtime.json, which Nix writes from
the same values as the --settings overlay (runtime.nix), so there is no second copy
here to drift. The overlay neutralises routing, profile, endpoint and auth-helper keys
from user, project and local settings; only managed settings outrank it, so those are
the one settings source this launcher reads.
"""

import json
import os
import plistlib
import pwd
import runpy
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

KEY_NAME = "AWS_BEARER_TOKEN_BEDROCK"
SERVICE_TIER_KEY = "ANTHROPIC_BEDROCK_SERVICE_TIER"
SERVICE_TIERS = frozenset({"", "default", "priority", "flex", "reserved"})
MAX_KEY_BYTES = 65536
MAX_SETTINGS_BYTES = 8 * 1024 * 1024
BOOTSTRAP_TIMEOUT = 20.0
SCRIPT_PATH = Path(__file__).resolve()
PIN_NAMES = frozenset({"FABLE", "OPUS", "SONNET", "HAIKU"})
RUNTIME_PATHS = (
    "python",
    "doppler_run",
    "process_control",
    "claude_overlay",
    "claude_home",
)
MANAGED_DIR = Path("/Library/Application Support/ClaudeCode")
MANAGED_PREFERENCES = Path("/Library/Managed Preferences")
MANAGED_PLIST = "com.anthropic.claudecode.plist"
AUTH_HELPERS = {
    "apiKeyHelper",
    "awsAuthRefresh",
    "awsCredentialExport",
    "gcpAuthRefresh",
}
SKIP_AUTH = {"CLAUDE_CODE_SKIP_BEDROCK_AUTH", "SKIP_BEDROCK_AUTH"}
FORBIDDEN_MODELS = {
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
    "CLAUDE_CODE_AUTO_MODE_MODEL",
    "CLAUDE_CODE_BG_CLASSIFIER_MODEL",
    "CLAUDE_CODE_MODEL_CATALOG",
    "CLAUDE_CODE_MODEL_CATALOG_URL",
    "CLAUDE_CODE_DISABLE_1M_CONTEXT",
    "CLAUDE_CODE_NO_MODEL_FALLBACK",
    "FALLBACK_FOR_ALL_PRIMARY_MODELS",
}
HOST_ENV = {
    "CLAUDE_CODE_CLIENT_DATA_URL",
    "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST",
    "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH",
    "CLAUDE_CODE_USE_COWORK_PLUGINS",
    "CLAUDE_CODE_MANAGED_SETTINGS_PATH",
    "CLAUDE_CODE_REMOTE_SETTINGS_PATH",
    "CLAUDE_CODE_SIMPLE",
    "CLAUDE_CODE_SAFE_MODE",
    "CLAUDE_CODE_SESSION_ACCESS_TOKEN",
    "CLAUDE_CODE_SESSION_KIND",
    "CLAUDE_CODE_BRIDGE_CHILD_MACHINE_SETTINGS",
    "CLAUDE_CODE_MOCK_REMOTE_SETTINGS",
    "CLAUDE_CODE_IDE_HOST_OVERRIDE",
    "CLAUDE_CODE_WORKSPACE_HOST_PATHS",
    "CLAUDE_PTY_HOST_EXEC",
}
HOST_PREFIXES = (
    "CLAUDE_CODE_HOST_",
    "CLAUDE_CODE_REMOTE",
    "CLAUDE_CODE_POLICY_",
    "CLAUDE_CODE_BRIDGE_",
    "CLAUDE_CODE_RESUME_",
    "CLAUDE_BG_",
    "CLAUDE_BRIDGE_",
)
AUTH_PREFIXES = (
    "AWS_",
    "ANTHROPIC_",
    "AZURE_",
    "OPENAI_",
    "DOPPLER_",
    "__DOPPLER_RUN_",
    "GROK_AUTH_PROVIDER_",
    "CLAUDE_CODE_OAUTH_",
    "CLAUDE_CODE_USE_",
    "CLAUDE_CODE_API_",
    "CLAUDE_CODE_GATEWAY_",
    "CLAUDE_CODE_FEDERATION_",
    "CLAUDE_CODE_CUSTOM_OAUTH_",
    "CLAUDE_CODE_SKIP_",
    "CLAUDE_GATEWAY_",
    "VERTEX_REGION_",
)
OTHER_AUTH = {
    "CLAUDE_CODE_HFI_BEARER_TOKEN",
    "CLAUDE_CODE_WEBSOCKET_AUTH_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_API_KEY",
    "GCLOUD_PROJECT",
    "GOOGLE_CLOUD_PROJECT",
    "CLOUD_ML_REGION",
    "CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE",
    "AGENT_PROXY_AUTH_TOKEN",
    "TSTRUCT_TOKEN",
    "CF_API_TOKEN",
    "CLOUDFLARE_API_TOKEN",
    "CF_TOKEN_CHARLIIE_RO",
    "CF_TOKEN_ANMO_RO",
}
STARTUP_ENV = {
    "BASH_ENV",
    "ENV",
    "BASHOPTS",
    "SHELLOPTS",
    "NODE_OPTIONS",
    "BUN_OPTIONS",
    "CLAUDE_CODE_EXTRA_BODY",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_SECURESTORAGE_CONFIG_DIR",
    "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL",
    "GIT_DIR",
    "GIT_COMMON_DIR",
    "GIT_WORK_TREE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
}
STARTUP_PREFIXES = ("PYTHON", "DYLD_", "LD_", "BASH_FUNC_", "GIT_CONFIG_", "BUN_ENV_")
CONFIG_FLAGS = {
    "--client-data-url",
    "--settings",
    "--setting-sources",
    "--managed-settings",
    "--config",
    "--config-file",
    "--config-path",
    "--profile",
    "--claude-home",
    "--project-config-root",
    "--cwd",
    "--add-dir",
    "--bare",
    "--safe-mode",
    "--sdk-url",
    "--input-format",
    "--await-initialize",
    "--await-claim",
    "--attach-serve",
    "--deep-link-cwd-b64",
    "--deep-link-origin",
    "--deep-link-repo",
    "--handle-uri",
    "--session-mirror",
    "--on-branch",
    "--worktree",
    "--teleport",
    "--remote",
    "--remote-control",
    "--rc",
    "--cloud",
    "--background",
    "--bg",
    "--forward-home-settings",
    "--environment",
    "--host",
    "--provider",
    "--base-url",
    "--endpoint",
    "--api-key",
    "--internal-emit",
    "--internal-exec",
    "--bedrock-preflight",
}
TRANSPORT_ENV = {
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
}
BOOTSTRAP_ENV = {
    "HOME",
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "TEMP",
    "TMP",
} | TRANSPORT_ENV
ERRORS = {
    "arguments": "caller settings, host/source overrides, or unsupported model arguments are not allowed",
    "runtime": "rebuild the Home Manager launcher; runtime.json is missing fields the launcher needs",
    "unsupported-client": "the configured Claude executable must resolve to an existing executable regular file",
    "unsupported-platform": "this launcher is reviewed for standalone macOS; use an approved entry on other platforms",
    "settings-unreadable": "the indicated managed settings source is unreadable, not a regular file, or too large",
    "settings-format": "the indicated managed settings source is not an unambiguous JSON object or plist",
    "managed-settings": "managed settings outrank the Bedrock overlay and set env, a URL, a proxy, or an auth helper; the personal bearer would follow them, so ask the administrator or use another provider",
    "skip-auth": "USER-RUN: unset Bedrock skip-auth, including empty entries, in the shell environment",
    "auth-helper": "USER-RUN: remove credential helpers from the shell environment",
    "host-source": "a host or dynamic managed source cannot be evaluated here; use its approved launcher, or have the administrator supply a reviewed static policy; do not bypass enforced policy",
    "service-tier": "USER-RUN: set ANTHROPIC_BEDROCK_SERVICE_TIER to default, priority, flex, reserved, or empty",
    "bootstrap-start": "Doppler bootstrap could not start; USER-RUN: check the fixed Home Manager runner",
    "bootstrap-failed": "Doppler bootstrap failed; USER-RUN: check the fixed profile and existing authentication in a separate shell",
    "bootstrap-timeout": "Doppler bootstrap timed out; no credential fallback was attempted",
    "bootstrap-cleanup": "a bootstrap descendant kept its pipes open after the group was killed; USER-RUN: inspect owned child processes before retrying",
    "bootstrap-output": "Doppler bootstrap returned unexpected output; no output was forwarded",
    "invalid-key": "Doppler did not deliver one bounded, nonempty printable bearer value",
    "emitter-boundary": "the fixed emitter received an unexpected credential environment",
    "cancelled": "cancelled; bootstrap children were terminated",
    "client-exec": "the resolved Claude executable could not start; no fallback was attempted",
    "unexpected": "startup failed safely; no settings values or child diagnostics were forwarded",
}


class LaunchError(Exception):
    def __init__(self, code: str, source: str = "launcher"):
        self.code = code
        self.source = source
        super().__init__(code)


@dataclass
class Prepared:
    binary: Path
    environment: dict[str, str]
    report: dict[str, Any]


def fail(code: str, source: str = "launcher") -> NoReturn:
    raise LaunchError(code, source)


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


class UniquePlistDict(dict[str, Any]):
    def __setitem__(self, key: str, value: Any) -> None:
        if key in self:
            raise ValueError
        super().__setitem__(key, value)


def invalid_constant(_value: str) -> NoReturn:
    raise ValueError


def read_optional(path: Path, source: str) -> bytes | None:
    try:
        # O_NONBLOCK: a FIFO in place of a settings file must not hang the launch.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                fail("settings-unreadable", source)
            data = handle.read(MAX_SETTINGS_BYTES + 1)
    except FileNotFoundError:
        if path.is_symlink():
            fail("settings-unreadable", source)
        return None
    except OSError:
        fail("settings-unreadable", source)
    if len(data) > MAX_SETTINGS_BYTES:
        fail("settings-unreadable", source)
    return data


def document(data: bytes, source: str, plist: bool = False) -> dict[str, Any]:
    try:
        value = (
            plistlib.loads(data, dict_type=UniquePlistDict)
            if plist
            else json.loads(
                data.decode("utf-8-sig"),
                object_pairs_hook=unique_object,
                parse_constant=invalid_constant,
            )
        )
    except (ValueError, UnicodeError, plistlib.InvalidFileException):
        fail("settings-format", source)
    if not isinstance(value, dict):
        fail("settings-format", source)
    return value


def string_map(value: Any) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    )


def load_runtime(path: str) -> dict[str, Any]:
    try:
        runtime = document(read_optional(Path(path), "runtime") or b"", "runtime")
    except LaunchError:
        fail("runtime")
    for name in RUNTIME_PATHS:
        value = runtime.get(name)
        if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
            fail("runtime")
    env, pins = runtime.get("claude_env"), runtime.get("model_pins")
    if not string_map(env) or KEY_NAME in env or "AWS_REGION" not in env:
        fail("runtime")
    if not string_map(pins) or set(pins) != PIN_NAMES:
        fail("runtime")
    binary = runtime.setdefault("claude_binary", "claude")
    if not isinstance(binary, str) or not binary or "\x00" in binary:
        fail("runtime")
    return runtime


def account() -> tuple[str, Path]:
    if sys.platform != "darwin":
        fail("unsupported-platform")
    user = pwd.getpwuid(os.getuid())
    return user.pw_name, Path(user.pw_dir)


def managed_sources(user: str) -> list[tuple[Path, bool]]:
    try:
        dropins = sorted(
            path
            for path in (MANAGED_DIR / "managed-settings.d").iterdir()
            if path.suffix == ".json" and not path.name.startswith(".")
        )
    except FileNotFoundError:
        dropins = []
    except OSError:
        fail("settings-unreadable", "managed-dropin")
    return [
        (MANAGED_DIR / "managed-settings.json", False),
        *((path, False) for path in dropins),
        (MANAGED_PREFERENCES / user / MANAGED_PLIST, True),
        (MANAGED_PREFERENCES / MANAGED_PLIST, True),
    ]


def check_managed(user: str) -> list[str]:
    # Managed settings outrank --settings, so a future MDM-pushed gateway, proxy or
    # helper would silently receive the personal bearer; stop instead.
    checked = []
    for path, plist in managed_sources(user):
        raw = read_optional(path, path.name)
        if raw is None:
            continue
        doc = document(raw, path.name, plist)
        routed = any("url" in key.lower() or "proxy" in key.lower() for key in doc)
        if doc.get("env") or routed or AUTH_HELPERS.intersection(doc):
            fail("managed-settings", path.name)
        checked.append(path.name)
    return checked


def is_host_env(key: str) -> bool:
    return key in HOST_ENV or key.startswith(HOST_PREFIXES)


def validate_service_tier(value: str, source: str) -> None:
    if value not in SERVICE_TIERS:
        fail("service-tier", source)


def validate_ambient(env: dict[str, str]) -> None:
    if SERVICE_TIER_KEY in env:
        validate_service_tier(env[SERVICE_TIER_KEY], "environment")
    keys = {key.upper() for key in env}
    if keys & SKIP_AUTH:
        fail("skip-auth", "environment")
    if any(is_host_env(key) for key in keys):
        fail("host-source", "environment")
    if AUTH_HELPERS.intersection(env):
        fail("auth-helper", "environment")


def sanitize_environment(
    env: dict[str, str], runtime: dict[str, Any], home: Path
) -> dict[str, str]:
    remove = (
        STARTUP_ENV
        | OTHER_AUTH
        | FORBIDDEN_MODELS
        | SKIP_AUTH
        | AUTH_HELPERS
        | {"CLAUDE_CONFIG_DIR"}
    )
    clean = {
        key: value
        for key, value in env.items()
        if key not in remove
        and not key.upper().startswith(AUTH_PREFIXES + STARTUP_PREFIXES)
    }
    if SERVICE_TIER_KEY in env:
        validate_service_tier(env[SERVICE_TIER_KEY], "environment")
        clean[SERVICE_TIER_KEY] = env[SERVICE_TIER_KEY]
    clean.update(runtime["claude_env"])
    clean["CLAUDE_CONFIG_DIR"] = runtime["claude_home"]
    clean["HOME"] = str(home)
    return clean


def resolve_client(runtime: dict[str, Any], env: dict[str, str]) -> Path:
    try:
        candidate = shutil.which(
            runtime["claude_binary"], path=env.get("PATH", os.defpath)
        )
        if candidate is None:
            fail("unsupported-client")
        path = Path(candidate).resolve(strict=True)
        if not stat.S_ISREG(path.stat().st_mode) or not os.access(path, os.X_OK):
            fail("unsupported-client")
    except (OSError, RuntimeError):
        fail("unsupported-client")
    return path


def validate_arguments(
    arguments: list[str], pins: dict[str, str]
) -> tuple[str, list[str]]:
    model = "opus"
    fallback = ["sonnet"]
    seen: set[str] = set()
    # Fable and Opus run with 1M context on Bedrock by default; the legacy [1m]
    # forms stay accepted and resolve to the same pins.
    allowed = {
        "fable",
        "opus",
        "fable[1m]",
        "opus[1m]",
        "sonnet",
        "haiku",
        *pins.values(),
    }
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            break
        flag, separator, inline = argument.partition("=")
        if flag in CONFIG_FLAGS or (
            argument.startswith(("-w", "-b")) and not argument.startswith("--")
        ):
            fail("arguments", "arguments")
        if flag not in {"--model", "--fallback-model"}:
            index += 1
            continue
        value = (
            inline
            if separator
            else (arguments[index + 1] if index + 1 < len(arguments) else "")
        )
        permitted = allowed if flag == "--model" else {"sonnet", pins["SONNET"]}
        if flag in seen or value not in permitted:
            fail("arguments", "arguments")
        seen.add(flag)
        model = value if flag == "--model" else model
        fallback = [value] if flag == "--fallback-model" else fallback
        index += 1 if separator else 2
    return model, fallback


def preflight(
    runtime: dict[str, Any], arguments: list[str], ambient: dict[str, str]
) -> Prepared:
    model, fallback = validate_arguments(arguments, runtime["model_pins"])
    validate_ambient(ambient)
    user, home = account()
    checked = check_managed(user)
    clean = sanitize_environment(ambient, runtime, home)
    binary = resolve_client(runtime, clean)
    report = {
        "status": "ok",
        "managed_sources": checked,
        "auth_helpers": "neutralised-by-overlay",
        "region": runtime["claude_env"]["AWS_REGION"],
        "model": model,
        "fallbackModel": fallback,
        "model_pins": runtime["model_pins"],
        "scope": "trusted-host-startup-check-not-request-binding",
        "proxy_tls_requires_user_trust": True,
    }
    return Prepared(binary, clean, report)


def validate_key(value: str) -> str:
    if (
        not value
        or value.startswith(("{", "[", '"'))
        or len(value) > MAX_KEY_BYTES
        or any(ord(char) < 33 or ord(char) > 126 for char in value)
    ):
        fail("invalid-key")
    return value


def emit_key(env: dict[str, str]) -> None:
    # macOS Python can add this nonsecret locale metadata before main.
    allowed = BOOTSTRAP_ENV | {
        KEY_NAME,
        "DOPPLER_CONFIG_DIR",
        "PWD",
        "SHLVL",
        "_",
        "__CF_USER_TEXT_ENCODING",
        "PYTHONNOUSERSITE",
    }
    # The Nix Python wrapper sets this before the isolated interpreter starts.
    if "PYTHONNOUSERSITE" in env and env["PYTHONNOUSERSITE"] != "true":
        fail("emitter-boundary")
    if set(env) - allowed:
        fail("emitter-boundary")
    sys.stdout.write(validate_key(env.get(KEY_NAME, "")))
    sys.stdout.flush()


def read_key(runtime: dict[str, Any], clean: dict[str, str]) -> str:
    command = [
        runtime["doppler_run"],
        "bedrock-claude",
        "--",
        runtime["python"],
        "-I",
        str(SCRIPT_PATH),
        "--internal-emit",
    ]
    env = {key: value for key, value in clean.items() if key in BOOTSTRAP_ENV}
    control = runpy.run_path(runtime["process_control"])
    try:
        output = control["capture"](
            command,
            env,
            timeout=BOOTSTRAP_TIMEOUT,
            limit=MAX_KEY_BYTES,
            reject_stderr=True,
        )
    except ValueError as error:
        code = {
            "timeout": "bootstrap-timeout",
            "start-or-io": "bootstrap-start",
            "output": "bootstrap-output",
            "output-limit": "bootstrap-output",
            "cleanup-failed": "bootstrap-cleanup",
        }.get(str(error), "bootstrap-failed")
        fail(code)
    try:
        return validate_key(output.decode("ascii"))
    except UnicodeError:
        fail("invalid-key")


def launch(runtime: dict[str, Any], arguments: list[str], ambient: dict[str, str]):
    # Claude reads its settings after exec, so a second check here could not close
    # that window; the overlay and the managed-settings stop are what hold.
    prepared = preflight(runtime, arguments, ambient)
    key = read_key(runtime, prepared.environment)
    command = [
        str(prepared.binary),
        "--settings",
        runtime["claude_overlay"],
        *arguments,
    ]
    try:
        os.execve(prepared.binary, command, prepared.environment | {KEY_NAME: key})
    except OSError:
        fail("client-exec")


def main(arguments: list[str] | None = None) -> int:
    try:
        args = list(sys.argv[1:] if arguments is None else arguments)
        if args == ["--internal-emit"]:
            emit_key(dict(os.environ))
            return 0
        if not args or args[0].startswith("-"):
            fail("arguments", "arguments")
        runtime = load_runtime(args[0])
        if args[1:] == ["--bedrock-preflight"]:
            report = preflight(runtime, [], dict(os.environ)).report
            print(json.dumps(report, sort_keys=True))
            return 0
        launch(runtime, args[1:], dict(os.environ))
        return 0
    except LaunchError as error:
        print(
            f"claude-bedrock: {error.code} ({error.source}): {ERRORS[error.code]}",
            file=sys.stderr,
        )
        return 130 if error.code == "cancelled" else 1
    except KeyboardInterrupt:
        print(f"claude-bedrock: cancelled: {ERRORS['cancelled']}", file=sys.stderr)
        return 130
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        safe_exception()
        return 1


def safe_exception(
    _type: Any = None, _value: Any = None, _traceback: Any = None
) -> None:
    print(f"claude-bedrock: unexpected: {ERRORS['unexpected']}", file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = safe_exception
    sys.exit(main())
