{
  config,
  pkgs,
  ...
}:
let
  hook = "${config.xdg.configHome}/git/hooks/main-pre-push";
in
{
  # Global Git 2.54 config-based pre-push hook, next to hk's in modules/apps/git.nix:
  # main and master move only by merges. See conf.d/git-hooks/main_pre_push.py.
  xdg.configFile."git/hooks/main-pre-push".source = pkgs.writeTextFile {
    name = "main-pre-push";
    executable = true;
    text =
      "#!${pkgs.python3}/bin/python3 -IS\n" + builtins.readFile ../../conf.d/git-hooks/main_pre_push.py;
  };
  programs.git.settings.hook.main-pre-push = {
    event = "pre-push";
    command = hook;
  };
}
