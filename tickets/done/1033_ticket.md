# Ticket 1033: Block files directory per database (`<db stem>.blocks/`)

Sub-ticket of 1030. `Store.__init__` in `tree_store.py` puts block files in `db_path.parent / "blocks"`.
Two databases in the same directory (e.g. `lynx_blocks.db` and `run_1018.db` in
`~/.local/share/lynx_blocks/`) share one `blocks/` folder. IDs are machine-wide only per DB (computed from the
rowid), so two DBs can produce the same `B-` ID and collide on the same file.

## Tasks
- The block files directory is `db_path.parent / (db_path.stem + ".blocks")`, e.g. `lynx_blocks.blocks/` for
  `lynx_blocks.db`. Put the rule in one helper in `tree_store.py` and use it everywhere (also `report.py`,
  which currently builds `path.parent / "blocks"` itself; grep for other places, e.g. `scripts/`).
- Migration of existing data, nothing deleted: when opening a DB whose new directory does not exist yet and
  the old `blocks/` exists, copy (do not move, the folder may be shared) the files of the blocks of this DB
  (IDs from its `blocks` table) into the new directory, keeping them read-only (chmod 444). Copy with
  temp + fsync + rename like the existing file write. A file whose content does not match what the DB expects
  (if the DB stores a size or hash, compare it; otherwise just copy) is logged, not copied.
- Update the docs that name the `blocks/` directory (`CONTRIBUTING.md`, ticket 1010 "Block storage" section,
  `config.example.yaml` if it mentions it).
- Tests: new path; two DBs in one directory get separate folders; migration copies only own files and leaves
  the old folder untouched; second open does not copy again.

## Acceptance Criteria
- [x] One helper for the directory, used everywhere
- [x] Migration copies, never moves or deletes
- [x] Tests green in both suites
