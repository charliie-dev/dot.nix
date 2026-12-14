{
  config,
  pkgs,
  lib,
  ...
}:
let
  isLinux = pkgs.stdenv.hostPlatform.isLinux;
  dockerConfigDir = "${config.xdg.configHome}/docker";
  dockerConfigFile = "${dockerConfigDir}/config.json";
  dockerLockFile = "${config.xdg.configHome}/.docker-config.lock";
  passwordStoreDir = "${config.xdg.dataHome}/password-store";
  gpgHome = "${config.xdg.dataHome}/gnupg";
  credentialsStore = if isLinux then "pass" else "osxkeychain";
  garCredentialHelpers = {
    "asia-east1-docker.pkg.dev" = if isLinux then "gcr" else "gcloud";
  };
  # The docker CLI itself is not from nixpkgs: Linux hosts use the apt docker,
  # macOS gets it from mise (aqua:docker/cli) so it can track colima's dockerd.
  dockerPackages = [
    pkgs.docker-credential-gcr
    pkgs.docker-credential-helpers
  ]
  ++ lib.optional isLinux pkgs.pass;
  bootstrapProgram = pkgs.writeShellApplication {
    name = "home-manager-docker-credentials";
    runtimeInputs = [
      pkgs.python3
    ]
    ++ lib.optionals isLinux [
      pkgs.gnupg
      pkgs.pass
    ];
    text = ''
      exec python3 -I ${./docker_credentials.py} "$@"
    '';
  };
  managerArgs = [
    "--docker-config"
    dockerConfigFile
    "--lock"
    dockerLockFile
    "--store"
    credentialsStore
  ]
  ++ lib.concatLists (
    lib.mapAttrsToList (registry: helper: [
      "--credential-helper"
      "${registry}=${helper}"
    ]) garCredentialHelpers
  )
  ++ lib.optionals isLinux [
    "--gnupg-home"
    gpgHome
    "--password-store"
    passwordStoreDir
  ];
in
{
  home = {
    packages = dockerPackages ++ [ bootstrapProgram ];
    sessionVariables = lib.mkIf isLinux {
      PASSWORD_STORE_DIR = passwordStoreDir;
    };

    # Late, so that a refusal here (inline credentials, a conflicting helper, an unusable pass
    # key) does not also hold back the package profile or the onFilesChange hooks.
    activation.dockerCredentials =
      lib.hm.dag.entryAfter [ "authorizedKeys" "installPackages" "onFilesChange" ]
        ''
          if [ -z "''${DRY_RUN_CMD:-}" ]; then
            ${bootstrapProgram}/bin/home-manager-docker-credentials ${lib.escapeShellArgs managerArgs}
          fi
        '';
  };
}
