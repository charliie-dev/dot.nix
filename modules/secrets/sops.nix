{
  config,
  pkgs,
  lib,
  src,
  enableSecrets ? false,
  enableSshSecrets ? enableSecrets,
  enableSigningAgent ? false,
  ...
}:
let
  sopsEnabled = enableSecrets || enableSshSecrets;
  sshDir = "${config.home.homeDirectory}/.ssh";
  authorizedKeys = "${sshDir}/authorized_keys";
  publicKey = "${sshDir}/id_ed25519.pub";
  # Commit signing uses a dedicated key held by its own agent at a fixed socket, so the
  # Claude Code sandbox can be granted signing without reaching the login agent or any
  # private key file. Public keys live in the store, readable inside the sandbox.
  isDarwin = pkgs.stdenv.hostPlatform.isDarwin;
  signingEnabled = enableSshSecrets && enableSigningAgent;
  signingDir = "${config.xdg.stateHome}/ssh-signing-agent";
  signingSocket = "${signingDir}/agent.sock";
  signingPublicKey = pkgs.writeText "ssh_signing_ed25519.pub" ''
    ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHfrdzYtjNmdafRqP5dgJHlGuyhNLa+7u0UiYrtzhT6q mail@charliie.dev git-signing
  '';
  # Keep the retired signing and login keys so commits they signed still verify.
  allowedSigners = pkgs.writeText "allowed_signers" ''
    mail@charliie.dev ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHfrdzYtjNmdafRqP5dgJHlGuyhNLa+7u0UiYrtzhT6q
    mail@charliie.dev ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINBXF1SSFbo8R/tqEv5SehMa2GfjVahfDzmppFJU23Z4
    mail@charliie.dev ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGAfO2WfhUg4O/duVOsrBKyuff9zQ868whgF/+UqTBZ3
    mail@charliie.dev ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGheUUiTRmXyksBogOM/P501ui/I+inefqrk8PMwA2La
  '';
  # git runs this instead of ssh-keygen, so only signing switches agents; ssh auth and
  # pushes keep the login agent.
  signingProgram = pkgs.writeShellScript "git-ssh-sign" ''
    SSH_AUTH_SOCK=${lib.escapeShellArg signingSocket} exec ${pkgs.openssh}/bin/ssh-keygen "$@"
  '';
  signingAgent = pkgs.writeShellScript "ssh-signing-agent" ''
    set -u
    umask 077
    mkdir -p ${lib.escapeShellArg signingDir}
    rm -f ${lib.escapeShellArg signingSocket}
    ${pkgs.openssh}/bin/ssh-agent -D -a ${lib.escapeShellArg signingSocket} &
    agent=$!
    trap 'kill "$agent" 2>/dev/null' EXIT INT TERM
    until [ -S ${lib.escapeShellArg signingSocket} ]; do sleep 0.2; done
    # sops-nix decrypts after login; keep trying until the key file appears.
    until SSH_AUTH_SOCK=${lib.escapeShellArg signingSocket} ${pkgs.openssh}/bin/ssh-add -q \
      ${lib.escapeShellArg config.sops.secrets.ssh_signing_ed25519.path}; do
      sleep 10
    done
    wait "$agent"
  '';
  # The login key is public, so it lives here rather than only in sops: authorized_keys no
  # longer depends on decryption succeeding. Rotate it here and in conf.d/sops/secrets.yaml
  # together; activation warns while the two differ.
  loginPublicKey = pkgs.writeText "ssh_ed25519.pub" ''
    ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJWY0VQ2b9kC3VRppy2Nf/vdNRUan1WG7/JXPpCpDrOf mail@charliie.dev
  '';
  authorizedKeysManager = pkgs.writeShellApplication {
    name = "manage-authorized-keys";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      exec python3 -I ${./authorized_keys.py} --key ${loginPublicKey} "$@"
    '';
  };
  sopsSyncLocked = pkgs.writeShellApplication {
    name = "sops-nix-sync-locked";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
            exec python3 - ${lib.escapeShellArg "${config.xdg.cacheHome}/sops-nix/decrypt.lock"} "$@" <<'PY'
      import fcntl
      import os
      import stat
      import sys

      lock_path, *command = sys.argv[1:]
      if not command:
          raise SystemExit("sops-nix-sync-locked: missing command")
      parent = os.path.dirname(lock_path)
      os.makedirs(parent, mode=0o700, exist_ok=True)
      st = os.lstat(parent)
      if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
          raise SystemExit("sops-nix lock directory has an unsafe type")
      if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
          raise SystemExit("sops-nix lock directory has unsafe ownership or mode")
      fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
      try:
          fst = os.fstat(fd)
          if not stat.S_ISREG(fst.st_mode) or fst.st_uid != os.getuid():
              raise SystemExit("sops-nix lock file has an unsafe type or owner")
          os.fchmod(fd, 0o600)
          os.set_inheritable(fd, True)
          fcntl.flock(fd, fcntl.LOCK_EX)
          os.execvp(command[0], command)
      finally:
          os.close(fd)
      PY
    '';
  };
in
lib.mkMerge [
  {
    home.packages = [ authorizedKeysManager ];
    home.activation.sops-nix-sync =
      if sopsEnabled then
        lib.hm.dag.entryAfter
          [
            (if pkgs.stdenv.hostPlatform.isDarwin then "setupLaunchAgents" else "reloadSystemd")
          ]
          (
            if pkgs.stdenv.hostPlatform.isDarwin then
              ''
                $DRY_RUN_CMD ${config.launchd.agents.sops-nix-sync.config.Program}
              ''
            else
              ''
                $DRY_RUN_CMD ${sopsSyncLocked}/bin/sops-nix-sync-locked \
                  ${config.systemd.user.systemctlPath} restart --user sops-nix
              ''
          )
      else
        lib.hm.dag.entryAfter [ "writeBoundary" ] "";
    # The node exists on every host so the order assertion below can see it; hosts without the
    # SSH baseline run nothing and never touch authorized_keys.
    home.activation.authorizedKeys = lib.hm.dag.entryAfter [ "sops-nix-sync" ] (
      lib.optionalString enableSshSecrets ''
        $DRY_RUN_CMD ${authorizedKeysManager}/bin/manage-authorized-keys \
          --authorized ${lib.escapeShellArg authorizedKeys} \
          --decrypted ${lib.escapeShellArg publicKey}
      ''
    );
    # Decryption finishes before authorized keys are written, and dockerCredentials
    # (modules/runtime/docker.nix) runs after both. The HM DAG silently drops a dependency on a
    # node that does not exist, so a renamed node reorders activation without any error. Check
    # the resulting order instead: a precedes b in every topological order exactly when making
    # a also wait for b closes a cycle. A missing node fails the check as well.
    assertions =
      let
        dag = config.home.activation;
        precedes =
          a: b:
          dag ? ${a}
          && dag ? ${b}
          && lib.hm.dag.topoSort (
            dag
            // {
              ${a} = dag.${a} // {
                after = dag.${a}.after ++ [ b ];
              };
            }
          )
          ? cycle;
        chain = [
          "writeBoundary"
          "sops-nix-sync"
          "authorizedKeys"
          "dockerCredentials"
        ];
      in
      map (pair: {
        assertion = precedes pair.fst pair.snd;
        message = "home.activation.${pair.fst} must run before home.activation.${pair.snd}";
      }) (lib.zipLists (lib.init chain) (lib.tail chain));
  }
  (lib.mkIf sopsEnabled {
    sops = {
      # builtins.path copies just this file into its own store path, keyed by
      # file content. Interpolating "${src}/..." directly would key it to the
      # hash of the whole flake source, so every repo change would rewrite the
      # sops manifest -> launchd plist chain, re-registering the agent (and
      # popping a BTM "background item added" notification) on every switch.
      defaultSopsFile = builtins.path {
        path = "${src}/conf.d/sops/secrets.yaml";
        name = "secrets.yaml";
      };
      age.keyFile = "${config.xdg.configHome}/age/keys.txt";
    };

    systemd.user.services.sops-nix.Service = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
      Type = lib.mkForce "oneshot";
    };

    # The explicit synchronous node above owns decryption ordering.
    home.activation.sops-nix = lib.mkForce (lib.hm.dag.entryAfter [ "writeBoundary" ] "");
  })
  (lib.mkIf enableSshSecrets {
    sops.secrets = {
      ssh_ed25519 = {
        path = "${sshDir}/id_ed25519";
        mode = "0600";
      };
      ssh_ed25519_pub = {
        path = publicKey;
        mode = "0644";
      };
      host_configuration.path = "${sshDir}/host_configuration";
    }
    // lib.optionalAttrs signingEnabled { ssh_signing_ed25519.mode = "0400"; };

    programs = {
      git =
        if signingEnabled then
          {
            signing.key = "${signingPublicKey}";
            settings.gpg.ssh = {
              program = "${signingProgram}";
              allowedSignersFile = "${allowedSigners}";
            };
          }
        # Hosts without the signing agent sign with the login key and never verify.
        else
          { signing.key = config.sops.secrets.ssh_ed25519_pub.path; };
      ssh.settings."*".IdentityFile = config.sops.secrets.ssh_ed25519.path;
    };

    launchd.agents.ssh-signing-agent = lib.mkIf (signingEnabled && isDarwin) {
      enable = true;
      waitForNixStore = false;
      config = {
        ProgramArguments = [ "${signingAgent}" ];
        RunAtLoad = true;
        KeepAlive = true;
      };
    };

    systemd.user.services.ssh-signing-agent = lib.mkIf (signingEnabled && !isDarwin) {
      Unit = {
        Description = "Dedicated git signing ssh-agent";
        After = [ "sops-nix.service" ];
      };
      Service = {
        ExecStart = "${signingAgent}";
        Restart = "always";
        RestartSec = 5;
      };
      Install.WantedBy = [ "default.target" ];
    };

    # Without lingering the user manager, and with it the agent, stops at logout. Read the
    # linger flag file: activation's PATH has no /usr/bin, so loginctl is not reachable.
    home.activation.sshSigningAgentLinger = lib.mkIf (signingEnabled && !isDarwin) (
      lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        user=$(id -un)
        if [ ! -e "/var/lib/systemd/linger/$user" ]; then
          warnEcho "ssh-signing-agent: run 'sudo loginctl enable-linger $user' so signing survives logout"
        fi
      ''
    );
  })
  (lib.mkIf enableSecrets {
    sops.secrets.doppler_token = {
      path = "${config.xdg.dataHome}/doppler/token";
      mode = "0400";
    };

    # TypeSafe (Jev) SDK 只讀 TYPESAFE_API_KEY。這把 key 要跨專案常駐,不走
    # doppler-run 的 process-scoped 注入,所以放 sops:activation 解密成 0400
    # 檔,.zshenv 啟動時讀進環境;值不經 nix store。找不到檔案(尚未 switch、
    # 尚未解密)就靜默跳過。
    sops.secrets.typesafe_api_key.mode = "0400";
    programs.zsh.envExtra = ''
      if [[ -r ${lib.escapeShellArg config.sops.secrets.typesafe_api_key.path} ]]; then
        export TYPESAFE_API_KEY="$(<${lib.escapeShellArg config.sops.secrets.typesafe_api_key.path})"
      fi
    '';
  })
]
