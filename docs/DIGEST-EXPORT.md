# Digest export — `mool digest export` (`moolmesh.digest.v1`)

`mool digest export` writes the daily or weekly digests **already stored** in
`daily_digests` (`~/.moolmesh/github.db`) to a folder of Markdown and JSON
files, one pair per repo and period. It is a read-only export: it **never calls
an LLM** and never generates a digest. A digest that was not stored before is
not exported.

```
mool digest export --since S [--until U] [--period daily|weekly] \
    [--repo R] --dir DIR [--min-level 3]
```

| Option | Meaning |
|---|---|
| `--since S` | Start of the range. Same formats as `mool digest backfill`: `Nd`, `Nw` or `YYYY-MM-DD`. Relative values count back from today (`60d` = 60 days ago); the default end is yesterday (local day). A fixed start date of today or later is rejected (`--since` must leave room up to yesterday, the backfill rule), even when an explicit later `--until` is given. |
| `--until U` | Optional inclusive end of the range, same formats (`Nd`, `Nw` or `YYYY-MM-DD`; relative values count back from today). Default: yesterday. |
| `--period daily\|weekly` | Digest period (default `daily`). Weekly ranges cover only complete Monday–Sunday weeks, like `digest backfill`; the file date is the Monday (`week_start`). |
| `--repo R` | Only this repo (`OWNER/REPO`, repo name or registered path); default: every registered repo. |
| `--dir DIR` | Required output directory. |
| `--min-level N` | Minimum digest level to export: `1`, `2` or `3` (default `3`). For each period the highest stored level that satisfies the minimum is exported: L3 if it exists, otherwise L2, and so on. Periods whose best stored level is below the minimum are counted as `salteados por nivel`. |

## Output layout

```
DIR/<repo-slug>/<period>-<date>.json
DIR/<repo-slug>/<period>-<date>.md
```

- `<period>` is `daily` or `weekly`; `<date>` is `YYYY-MM-DD` (for weekly it is
  the week's Monday, `week_start`).
- `<repo-slug>` is a filesystem-safe slug of the repo label: the `/` joining
  owner and repo becomes `__` and each segment is sanitized separately
  (characters outside `A-Z`, `a-z`, `0-9`, `.`, `_` and `-` become `-`, runs of
  dots collapse and the ends are trimmed). `acme/widget` becomes
  `acme__widget`; because the separator is kept, labels that only differ in
  where the slash falls do not collide (`a-b/c` is `a-b__c` and `a/b-c` is
  `a__b-c`).
- With `[workspace] hide_project_names = true`, the label is first masked with
  `masked_label` and the slug is derived from **that** masked label: the real
  owner/repo never appears in the directory name or the files. For example
  `masked_label("acme/widget", true)` is `hidden:<16 hex>`, whose slug is
  `hidden-<16 hex>` (the colon is not filesystem-safe).

The JSON document is canonical UTF-8 with sorted keys, 2-space indent and a
trailing newline. The Markdown file has a YAML front matter with the same key
fields and then the narrative.

## Schema `moolmesh.digest.v1`

Machine-readable JSON Schema:
[`docs/schema/digest.v1.schema.json`](schema/digest.v1.schema.json).

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | Always `"moolmesh.digest.v1"`. |
| `repo` | string | Repo label (`owner/name`); `masked_label(repo, true)` under `hide_project_names`. Never the real name when masking is on. |
| `period` | string | `"daily"` or `"weekly"`. |
| `date` | date | Daily only: local day (`YYYY-MM-DD`). |
| `week_start` | date | Weekly only: Monday of the week (`YYYY-MM-DD`). |
| `level` | integer | Exported digest level (`1`, `2` or `3`). |
| `narrative` | string | The L3 narrative if present; otherwise the digest's L2 text (`text`). |
| `figures` | object | L1 figures from the digest's stored `stats`: `commits`, `lines_added`, `lines_removed`, `authors` (count), `prs_merged`, `prs_opened`, `issues_closed`, `issues_opened`. Non-negative integers. |
| `generated_at` | string | When the digest was stored (`daily_digests.created_at`, or the digest's `generated_at` when present). |
| `exported_at` | string | UTC time of this export (`YYYY-MM-DDTHH:MM:SSZ`). |
| `moolmesh_version` | string | Version of MoolMesh that performed the export. |

Example (fictional):

```json
{
  "date": "2026-04-15",
  "exported_at": "2026-04-20T10:00:00Z",
  "figures": {
    "authors": 1,
    "commits": 2,
    "issues_closed": 1,
    "issues_opened": 1,
    "lines_added": 12,
    "lines_removed": 3,
    "prs_merged": 1,
    "prs_opened": 1
  },
  "generated_at": "2026-04-16T02:10:00+00:00",
  "level": 3,
  "moolmesh_version": "1.41.0",
  "narrative": "El repo acme/widget cerró 1 PR y 1 issue; se tocaron 2 commits en src/app.py.",
  "period": "daily",
  "repo": "acme/widget",
  "schema": "moolmesh.digest.v1"
}
```

The companion Markdown:

```markdown
---
schema: "moolmesh.digest.v1"
repo: "acme/widget"
period: "daily"
date: "2026-04-15"
level: 3
figures:
  authors: 1
  commits: 2
  issues_closed: 1
  issues_opened: 1
  lines_added: 12
  lines_removed: 3
  prs_merged: 1
  prs_opened: 1
generated_at: "2026-04-16T02:10:00+00:00"
exported_at: "2026-04-20T10:00:00Z"
moolmesh_version: "1.41.0"
---

El repo acme/widget cerró 1 PR y 1 issue; se tocaron 2 commits en src/app.py.
```

## Masking (`hide_project_names`)

With `[workspace] hide_project_names = true`:

- `repo` is `masked_label(owner/name, true)` and the directory slug is derived
  from that masked label.
- `narrative` goes through `hub.digests.privacy.mask_repo_text`: occurrences
  of the full repo label, the owner and the repo name are replaced with
  `masked_label` (case-insensitive, token boundaries treat `/`, `-`, `_` and
  punctuation as separators), covering branches, paths, PR/issue titles and
  author names that contain them. `figures` carries only the eight L1 counts
  (non-negative integers), so it contains no names.
- This also applies to a digest that was **stored** with real names (for
  example generated by the local provider with `hide_project_names` off): the
  export masks it on the way out.

As in digest prompts, glued camelCase names (`acmeWidget`, `WidgetHelper`) and
names with a letter or digit glued on (`widget2`) are not masked by
`mask_repo_text`.

## Writing: atomic, idempotent, private

- **Atomic:** every file is written to a `.tmp` file in the same directory,
  flushed with `fsync`, then moved with `os.replace`.
- **Idempotent by content hash:** the hash excludes the volatile `exported_at`.
  If the payload and the rendered Markdown are identical to what is already on
  disk, the files are **not rewritten** and their mtime does not change. If the
  content changed (for example an L3 appeared where an L2 was exported), both
  files are replaced.
- **Coherent pair:** the `.md` and `.json` of a digest always share the same
  `exported_at`. When one side is missing or damaged and the other side still
  matches the content, only the missing side is written and it reuses the
  existing side's `exported_at` (the existing file is not touched). A
  pre-existing pair whose two `exported_at` values differ is reconciled the
  same way on the next run, keeping the JSON value.
- **Report:** the final line prints the counters: `escritos` (written),
  `sin cambios` (unchanged) and `salteados por nivel` (skipped because the
  stored level was below `--min-level`), plus the total. Per-entry lines name
  the repo label (masked under `hide_project_names`), date, period and action;
  no absolute paths are printed.
- **Permissions:** directories created by the export are `0700` and files are
  `0600` (explicitly set, independent of `umask`). Existing parent directories
  keep their mode.
- **No host data:** the exported files contain no absolute paths, no machine
  name and no database path. Do not pass absolute paths in digest data.

Exit code `0` on success; `2` for invalid arguments, an unknown `--repo` or a
missing `github.db`.
