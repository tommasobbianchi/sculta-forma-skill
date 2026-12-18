# sculta-forma-skill

A Claude Code skill that keeps one text script (`model.forma`, the IR) as the single shape representation between a VLM, an LLM, a CAD app and an orchestrator. The engine is [Sculta](https://github.com/wrong-nebula/sculta) (GPL-3.0), a successor of Forma. This repo holds only the skill, not Sculta itself.

- `SKILL.md`: when it fires and the IR rules
- `scripts/compare.py`: IR or mesh against a CAD export (volume, bbox, slices); exit 0 match, 1 differ, 2 refused
- `scripts/orca_bridge.py`: IR to Orca CAD over its socket (`--host` defaults to 127.0.0.1)
- `scripts/trigger.py`: hook that reminds or blocks CAD work done without the IR
- `PITCH_IT.md`: presentazione in italiano con immagini
- tests: `python3 scripts/test_compare.py` etc. (need `sculta` on PATH)

Install: copy to `~/.claude/skills/forma-model/`. License: GPL-3.0-or-later.
