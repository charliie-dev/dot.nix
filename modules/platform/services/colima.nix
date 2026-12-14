{
  config,
  lib,
  pkgs,
  ...
}:

# Colima is the Darwin Docker host; Linux uses its system Docker service.
let
  profile = config.services.colima.profiles.default;
in
lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
  services.colima = {
    enable = true;

    profiles.default = {
      isActive = true;
      isService = true;
      # The active Docker context selects Colima. Avoid an environment variable
      # that would override all contexts and remain stale across VM migrations.
      setDockerHost = false;

      settings = {
        cpu = 6;
        memory = 12;
        disk = 100;
        runtime = "docker";
        kubernetes.enabled = false;
        vmType = "vz";
        mountType = "virtiofs";
        mountInotify = true;
      };
    };
  };

  launchd.agents.colima-default = {
    # Colima uses the GUI domain for VZ. Skip HM's /bin/sh wait4path wrapper so
    # the agent appears as colima-default rather than sh.
    waitForNixStore = false;
    config = {
      # services.colima only forwards DOCKER_CONFIG when programs.docker-cli is
      # enabled. Use the mutable XDG config managed by modules/runtime/docker.nix.
      EnvironmentVariables.DOCKER_CONFIG = "${config.xdg.configHome}/docker";
      # Before starting, drop stale Lima pid files (see colima-stale-pids.sh; kept in its
      # own file so its test runs without colima's closure). mkForce replaces upstream's
      # ProgramArguments, so the exec line mirrors its `colima start` flags.
      ProgramArguments = lib.mkForce [
        "${pkgs.writeShellScript "colima-default-start" ''
          ${builtins.readFile ./colima-stale-pids.sh}
          exec ${lib.getExe config.services.colima.package} start default -f \
            --activate=${lib.boolToString profile.isActive} \
            --save-config=${lib.boolToString (profile.settings == { })}
        ''}"
      ];
      # Upstream only restarts on exit 0; also retry after failures, throttled.
      KeepAlive = lib.mkForce true;
      ThrottleInterval = 30;
    };
  };

  # launchd does not create parents for StandardOutPath. Ensure the native
  # module's default $XDG_STATE_HOME/colima/default.log can be opened before the
  # agent is bootstrapped.
  home.activation.colimaStateDir =
    lib.hm.dag.entryBetween [ "setupLaunchAgents" ] [ "writeBoundary" ]
      ''
        mkdir -p "${config.xdg.stateHome}/colima"
        chmod 700 "${config.xdg.stateHome}/colima"
      '';
}
