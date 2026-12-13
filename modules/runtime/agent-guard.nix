_: {
  # The agent-guard hooks and the rm shim now ship in the kura agent-guard plugin. The plugin reads
  # the user's list of production names at run time from this path, so it stays managed here.
  xdg.configFile."agent-guard/prod-targets.toml".source = ../../conf.d/agent-guard/prod-targets.toml;
}
