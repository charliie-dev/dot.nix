{ lib, ... }:
let
  # Claude Code subagent definitions (conf.d/claude-agents/*.md), read from
  # $CLAUDE_CONFIG_DIR/agents. The pr-review skill dispatches the reviewers; their
  # standards live in the skill (~/.agents/skills/pr-review), installed by
  # `mise run skills:install`. LICENSE files stay in the repo only.
  dir = ../../conf.d/claude-agents;
  agents = lib.filterAttrs (name: type: type == "regular" && lib.hasSuffix ".md" name) (
    builtins.readDir dir
  );
in
{
  xdg.configFile = lib.mapAttrs' (
    name: _: lib.nameValuePair "claude/agents/${name}" { source = dir + "/${name}"; }
  ) agents;
}
