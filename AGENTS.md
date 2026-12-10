# Escalation

[Project instructions](CLAUDE.md) cover development, testing and pull requests.

## Maintenance guides

- [Update pydcs](.claude/skills/update-pydcs/SKILL.md) covers DCS releases and merged dependency updates.
- [Mod support](.claude/skills/mod-support/SKILL.md) covers new mods, updates, catalog compatibility and save migrations.

Both guides use the project root and an activated Python environment. A worktree
can reuse the main checkout's `.venv` interpreter by absolute path. Dependency
updates can be tested in a separate environment.

Adapted from [Retribution #1000](https://github.com/dcs-retribution/dcs-retribution/pull/1000)
and [#1002](https://github.com/dcs-retribution/dcs-retribution/pull/1002).
