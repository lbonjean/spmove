# Project instructions

<!-- project-standards:start -->
## Project standards snapshot

Read the relevant OpenSpec specs: list them with `openspec list --specs` and
read each with `openspec show "<spec-id>" --type spec`. Without the CLI, read
`openspec/specs/` directly and report that specs from a declared `store:`
could not be resolved. Documents in `.development-history/legacy/` are
reference only; ignore sections marked as overruled by an OpenSpec change.
Then read [PROJECT_STANDARDS.md](../PROJECT_STANDARDS.md) before planning, changing or
reviewing this project: its header, Project overrides, Read index and baseline
sources, then the modules whose triggers match the task and the reading
dependencies whose conditions apply, recursively, reading each target once. When
a condition is unclear, read the target. Read the complete snapshot for
whole-project reviews, requested refreshes, and a snapshot without a Read index.

Precedence, highest first:

1. Explicit user and higher-priority platform instructions.
2. The project specification: the OpenSpec specs.
3. Project-local agent instructions: root and nested `AGENTS.md` files,
   path-specific instructions, project lessons, and documented project
   conventions and architecture decisions.
4. PROJECT_STANDARDS.md.

List each project-local exception as a project override in the snapshot; when one
is not recorded, follow the project-local instruction and report the missing
override.

When planning, reviewing or changing part of the project, read the project
lessons root index `.development-history/lessons/INDEX.md`, or
`prompts/lessons/INDEX.md` when the former does not exist, then the relevant
category index, then only the matching active lessons.

When the snapshot exists, use it instead of reading personal standards baseline,
catalog, or modules. Source references are provenance only. Do not silently fall
back to personal files if the snapshot is incomplete. Report missing coverage;
refresh only when requested using the `lb-project-standards` skill.
<!-- project-standards:end -->
