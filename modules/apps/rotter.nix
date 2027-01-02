{ pkgs, ... }:
{
  # After a change here, run `rotter parser install` on each machine: rotter never builds a
  # grammar from `extract` or a hook.
  xdg.configFile."rotter/config.toml".source = (pkgs.formats.toml { }).generate "rotter-config.toml" {
    languages = [
      "hcl"
      "javascript"
      "python"
      "typescript"
    ];
  };
}
