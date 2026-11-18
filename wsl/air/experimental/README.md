# Uncommitted shader translator research snapshot

This package preserves the four uncommitted AIR translator files found in the
b1 mega worktree during the November 17 overnight-work integration. They diverge
from the committed translator and have not been verified against its complete
shader corpus. The main `air` package remains the canonical committed version;
this alternative can be imported explicitly as `air.experimental`.

The original files and tracked patch were backed up before integration. Nothing
in the runtime imports this experimental package automatically.
