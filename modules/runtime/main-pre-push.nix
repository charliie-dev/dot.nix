{ pkgs, ... }:
let
  hook = pkgs.writeTextFile {
    name = "main-pre-push";
    executable = true;
    text =
      "#!${pkgs.python3}/bin/python3 -IS\n" + builtins.readFile ../../conf.d/git-hooks/main_pre_push.py;
  };
in
{
  # Global Git 2.54 config-based pre-push hook, next to hk's in modules/apps/git.nix:
  # main and master move only by merges. See conf.d/git-hooks/main_pre_push.py. The
  # command is the store path itself, so no file in $HOME can be removed to skip it.
  programs.git.settings.hook.main-pre-push = {
    event = "pre-push";
    command = "${hook}";
  };
}
