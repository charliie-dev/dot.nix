#!/usr/bin/env bats
# ci-covers: modules/apps/ssh.nix modules/apps/zsh/completion.nix modules/secrets/doppler.nix modules/secrets/sops.nix

REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"

setup_file() {
  MATRIX_JSON="$BATS_FILE_TMPDIR/ssh-secret-matrix.json"
  export MATRIX_JSON
  nix eval --json --impure --expr "
    let
      f = builtins.getFlake \"git+file://$REPO\";
      hostDefs = import $REPO/hosts.nix;
      # Expected groups follow flake.nix: a shared host is its base host's flags overlaid by its own,
      # enableSshSecrets defaults to enableSecrets, and signing needs the SSH baseline.
      effective = h: if h ? sharedConfig then hostDefs.\${h.sharedConfig} // h else h;
      expect = h:
        let
          app = h.enableSecrets or false;
          ssh = h.enableSshSecrets or app;
        in { inherit app ssh; sign = ssh && (h.enableSigningAgent or false); };
      synthetic = enableSecrets: enableSshSecrets:
        f.lib.mkHomeConfiguration \"synthetic\" {
          system = \"x86_64-linux\";
          roles = [ ];
          homeDirectory = \"/home/charles\";
          inherit enableSecrets enableSshSecrets;
        };
      summarize = configuration:
        let
          cfg = configuration.config;
          packages = map (package: package.name or \"\") cfg.home.packages;
          activation = cfg.home.activation;
          sshConfig = cfg.home.file.\".ssh/config\".text;
        in {
          secrets = builtins.attrNames cfg.sops.secrets;
          hasDopplerPackage = builtins.any (name: builtins.match \"doppler-[0-9].*\" name != null) packages;
          hasDopplerWrapper = builtins.any (name: builtins.match \"doppler-run.*\" name != null) packages;
          hostInclude = builtins.elem \"~/.ssh/host_configuration\" cfg.programs.ssh.includes;
          identityFile = builtins.length (builtins.split \"IdentityFile\" sshConfig) > 1;
          signingKey = cfg.programs.git.signing.key or null;
          allowedSigners = cfg.programs.git.settings.gpg.ssh.allowedSignersFile or null;
          zshHostPreview = builtins.length (builtins.split \"host_configuration\" cfg.programs.zsh.initContent) > 1;
          authorizedEnabled = builtins.length (builtins.split \"manage-authorized-keys\" activation.authorizedKeys.data) > 1;
          sopsSyncActive = activation.sops-nix-sync.data != \"\";
          sopsService = cfg.systemd.user.services ? sops-nix;
          sopsAgent = cfg.launchd.agents ? sops-nix-sync;
        };
    in {
      hosts = builtins.mapAttrs (name: h:
        summarize f.homeConfigurations.\${name} // { expected = expect (effective h); }) hostDefs;
      falseFalse = summarize (synthetic false false);
      appOnly = summarize (synthetic true false);
    }
  " > "$MATRIX_JSON"
}

assert_matrix() {
  name="$1"
  app="$2"
  ssh="$3"
  sign="$4"
  if ! jq -e --arg name "$name" --argjson app "$app" --argjson ssh "$ssh" --argjson sign "$sign" '
    .hosts[$name] as $h
    | ($h.secrets | sort) ==
        ((if $app then ["doppler_token", "typesafe_api_key"] else [] end)
         + (if $ssh then ["host_configuration", "ssh_ed25519", "ssh_ed25519_pub"] else [] end)
         + (if $sign then ["ssh_signing_ed25519"] else [] end) | sort)
    and $h.hasDopplerPackage == $app
    and $h.hasDopplerWrapper == $app
    and $h.hostInclude == $ssh
    and $h.identityFile == $ssh
    and ($h.signingKey != null) == $ssh
    and ($h.allowedSigners != null) == $sign
    and $h.zshHostPreview == $ssh
    and $h.authorizedEnabled == $ssh
    and $h.sopsSyncActive == ($app or $ssh)
    and ($h.sopsService or $h.sopsAgent) == ($app or $ssh)
  ' "$MATRIX_JSON" >/dev/null; then
    jq --arg name "$name" '.hosts[$name]' "$MATRIX_JSON" >&2
    return 1
  fi
}

@test "every host in hosts.nix gets the secret groups its flags select" {
  count=0
  while IFS=$'\t' read -r host app ssh sign; do
    assert_matrix "$host" "$app" "$ssh" "$sign"
    count=$((count + 1))
  done < <(jq -r '.hosts | to_entries[] | [.key, .value.expected.app, .value.expected.ssh, .value.expected.sign] | @tsv' "$MATRIX_JSON")
  [ "$count" -eq "$(nix eval --impure --expr "builtins.length (builtins.attrNames (import $REPO/hosts.nix))")" ]
}

@test "synthetic unspecified policy evaluates to both groups disabled" {
  jq -e '
    .falseFalse.secrets == []
    and (.falseFalse.hasDopplerPackage | not)
    and (.falseFalse.hasDopplerWrapper | not)
    and (.falseFalse.hostInclude | not)
    and (.falseFalse.identityFile | not)
    and (.falseFalse.zshHostPreview | not)
    and (.falseFalse.authorizedEnabled | not)
    and (.falseFalse.sopsSyncActive | not)
    and (.falseFalse.sopsService | not)
  ' "$MATRIX_JSON" >/dev/null
}

@test "synthetic application-only policy decrypts Doppler and leaves SSH inert" {
  jq -e '
    .appOnly.secrets == ["doppler_token", "typesafe_api_key"]
    and .appOnly.hasDopplerPackage
    and .appOnly.hasDopplerWrapper
    and (.appOnly.hostInclude | not)
    and (.appOnly.identityFile | not)
    and (.appOnly.zshHostPreview | not)
    and (.appOnly.authorizedEnabled | not)
    and .appOnly.sopsSyncActive
    and .appOnly.sopsService
  ' "$MATRIX_JSON" >/dev/null
}
