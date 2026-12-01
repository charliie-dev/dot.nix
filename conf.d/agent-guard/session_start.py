"""SessionStart: put the agent-only rm first on PATH for this Claude Code session.

Claude Code sources $CLAUDE_ENV_FILE before every Bash call. Hosts that do not set
it (Grok, older Claude Code) get no change.
"""

import os
import shlex
import sys

BIN = "@bin@"


def main():
    sys.stdin.buffer.read()
    target = os.environ.get("CLAUDE_ENV_FILE")
    if not target:
        return 0
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(f'export PATH={shlex.quote(BIN)}:"$PATH"\n')
    return 0


if __name__ == "__main__":
    sys.exit(main())
