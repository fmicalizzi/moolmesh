# Activity export — schema `activity.v1` (`moolmesh.activity`)

`mool activity export` writes a deterministic JSON document with the
coordination data cached in `github.db`: issues and pull requests active in a
range of local days, their Projects v2 board fields, the references extracted
from their text and the API, and their timeline status history. It is the
per-item companion to [`snapshot.v1`](snapshot.v1.md):

- `snapshot.v1` stays the contract for period **counts** and merged-PR stats
  (mool-ops reads it; it does not change);
- `activity.v1` adds the **elements, board fields, links and state changes**
  that the sentinel needs for direction, flow and who works on what;
- `mool-ops.activity` (in the external mool-ops repo) is a different file with
  per-local-day counts; this schema does not replace or contradict it.

Contract version: `schema_version` `"1.0"` (`schema: "activity.v1"`,
`kind: "moolmesh.activity"`). A new optional field bumps the minor; a removal
or rename the major.

```
mool activity export --since YYYY-MM-DD --until YYYY-MM-DD \
    [--repo OWNER/NAME ...] [--output FILE] [--allow-incomplete]
```

Read-only: `github.db` is opened `mode=ro`; there is no GitHub API call and no
migration. On a `github.db` from before the coordination migrations the export
still works without migrating it: legacy board cards come out with
`project_id: ""` and `fields: []`, and `references` and `events` are empty.
`exclude_owners` / `exclude_repos` repos answer exactly like unregistered ones.

## Example (fictional)

```json
{
  "schema": "activity.v1",
  "schema_version": "1.0",
  "kind": "moolmesh.activity",
  "timezone": "America/Costa_Rica",
  "period": {"start": "2026-11-02", "end": "2026-11-03", "days": 2},
  "repos": [
    {
      "repo": {"id": 1001, "label": "acme-dev/portal", "kind": "code"},
      "org": "acme",
      "freshness": {"complete": true},
      "elements": [
        {
          "number": 10,
          "type": "pull_request",
          "title": "fix(cart): keep coupon after refresh",
          "state": "closed",
          "author": "alice",
          "assignees": ["bob"],
          "labels": ["bug"],
          "milestone": {"number": 3, "title": "R3", "state": "open",
                        "due_on": "2026-11-30T00:00:00Z"},
          "created_at": "2026-10-30T12:00:00Z",
          "updated_at": "2026-11-02T17:00:00Z",
          "closed_at": "2026-11-02T17:00:00Z",
          "pr": {
            "state": "merged",
            "merged_at": "2026-11-02T17:00:00Z",
            "additions": 340,
            "deletions": 80,
            "files_changed": 9,
            "closes": ["acme-dev/portal#5"]
          }
        }
      ],
      "board": [
        {
          "item_id": "PVTI_item1",
          "project_id": "PVT_board",
          "project": "Acme Roadmap",
          "content_type": "PullRequest",
          "content_number": 10,
          "title": "fix(cart): keep coupon after refresh",
          "status": "In review",
          "fields": [
            {"name": "Estado", "type": "single_select", "value": "In review"},
            {"name": "Fecha", "type": "date", "value": "2026-11-05",
             "date": "2026-11-05"},
            {"name": "Puntos", "type": "number", "value": "3", "number": 3.0},
            {"name": "Sprint", "type": "iteration", "value": "Sprint 4",
             "detail": {"iteration_id": "it1", "start_date": "2026-11-02",
                        "duration": 14}}
          ]
        }
      ],
      "references": [
        {"source_number": 10, "source_field": "body", "source_id": "",
         "ref_type": "closing", "target_repo": "acme-dev/portal",
         "target_number": 5, "target_code": ""}
      ],
      "events": [
        {"item_number": 10, "event_id": "12345", "event_type": "status_changed",
         "field": "Estado", "old_value": "In progress", "new_value": "In review",
         "actor": "alice", "occurred_at": "2026-11-02T15:00:00Z"}
      ],
      "notes": []
    }
  ]
}
```

## Header fields

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | Always `"activity.v1"`. |
| `schema_version` | string | `"1.0"`; follows the contract-version rule above. |
| `kind` | string | Always `"moolmesh.activity"` (distinct from `mool-ops.activity`). |
| `timezone` | string | Zone that defines local days: `[user] timezone`, `"UTC"` or the named system zone, same rule as `snapshot.v1`. |
| `period` | object | `start`, `end` (local days, inclusive), `days`. |
| `repos` | array | Repositories in the export, sorted by numeric GitHub id then label. With `--repo` repeated, only those; without it, every registered repo except `exclude_owners`/`exclude_repos`. |

## Per-repo object

| Field | Type | Meaning |
|---|---|---|
| `repo` | object | `id` (numeric GitHub id or `null`), `label` (`owner/name`), `kind` (`code` or `board`; a clone-less `remote` code repo is `code`). |
| `org` | string | Client alias of the owner (`client_owner_aliases` / registry), else the owner, same rule as `snapshot.v1`'s `org`. |
| `freshness` | object | `complete: true` when the repo's last successful GitHub sync happened after the end of `until`; otherwise `complete: false` plus `last_github_sync_at` (UTC or `null`) and a note. Without `--allow-incomplete` an incomplete repo is refused (exit 3). |
| `elements` | array | Issues and PRs active in the period, sorted by `number`. |
| `board` | array | Current Projects v2 cards of those elements (change 1), sorted by `(project_id, item_id)`. |
| `references` | array | References whose `source_number` is an element of this export (change 2), sorted by the tuple below. |
| `events` | array | Timeline status history of the exported elements (change 3), oldest first by `(item_number, occurred_at, event_id)`. |
| `notes` | array of strings | Automatic notes (e.g. an incomplete period allowed with `--allow-incomplete`). |

### Element selection

An issue or PR is an element of the export when at least one of these holds:

- `created_at`, `updated_at`, `closed_at` or `pr_merged_at` falls on a local
  day in `period.start..period.end`; or
- one of its stored timeline events occurred on a day in the period.

Elements are the full cached row, not only the change of the period.

### `elements[]`

| Field | Type | Meaning |
|---|---|---|
| `number` | integer | Issue/PR number. |
| `type` | string | `issue` or `pull_request`. |
| `title` | string | Cached title. |
| `state` | string | `open` or `closed` (as GitHub returned it). |
| `author` | string | GitHub login (empty string when unknown/deleted). |
| `assignees` | array of strings | Sorted. |
| `labels` | array of strings | Sorted. |
| `milestone` | object or `null` | `number`, `title`, `state`, `due_on` from `github_milestones` when the element has a milestone; title/state may be `null` if the milestone row is not cached. |
| `created_at`, `updated_at`, `closed_at` | string or `null` | UTC `YYYY-MM-DDTHH:MM:SSZ`. |
| `pr` | object or `null` | Present for `pull_request`; `null` for issues. |
| `pr.state` | string or `null` | Pipeline state (`draft`, `review`, `approved`, `merged`, `closed`). |
| `pr.merged_at` | string or `null` | UTC timestamp. |
| `pr.additions`, `pr.deletions`, `pr.files_changed` | integer or `null` | Cached per-PR stats; `null` until fetched. |
| `pr.closes` | array of strings | Sorted qualified `owner/repo#n` from GitHub's closing references (`github_pr_closing_refs`), the same form as `snapshot.v1`'s `by_pr[].closes`. |

### `board[]` (change 1)

Only cards whose `content_number` is an exported element number are included.
Fields are sorted by `name`; each field keeps its type:

| Field | Type | Meaning |
|---|---|---|
| `item_id`, `project_id`, `project` | string | Card id, Project v2 id and title. |
| `content_type` | string | `Issue`, `PullRequest` or `DraftIssue` as stored. |
| `content_number` | integer | Issue/PR number (joins to `elements[].number`). |
| `title`, `status` | string / string or null | Card title and its `Status` value (if any). |
| `fields` | array | Each `{name, type}` plus optional `value`, `date`, `number`, `detail`: `type` is `single_select`, `iteration`, `date`, `number` or `text`; `date` holds the ISO date for `date` fields (also in `value`), `number` the numeric value for `number` fields, `detail` the iteration metadata (`iteration_id`, `start_date`, `duration`) when present. |

### `references[]` (change 2)

| Field | Type | Meaning |
|---|---|---|
| `source_number` | integer | Element the reference was found in. |
| `source_field` | string | `title`, `body`, `comment` or `api` (parent/sub-issue from the API). |
| `source_id` | string | Comment id for `comment`; empty otherwise. |
| `ref_type` | string | `issue` (`#n`), `cross_repo` (`owner/repo#n`), `url` (issue/PR URL), `closing` (closing keyword), `external` (configured `reference_patterns`), `sub_issue` or `parent`. |
| `target_repo` | string | Qualified `owner/repo`; for relative references it is the source repo; empty for external codes. |
| `target_number` | integer | Target issue/PR number; `0` for external codes. |
| `target_code` | string | Matched external code; empty otherwise. |

### `events[]` (change 3)

| Field | Type | Meaning |
|---|---|---|
| `item_number` | integer | Element number. |
| `event_id` | string | GitHub event id or deterministic `h:<sha1>`. |
| `event_type` | string | `closed`, `reopened` or `status_changed`. |
| `field` | string | Project field name for `status_changed` (usually `Status`); empty for closed/reopened. |
| `old_value`, `new_value` | string or `null` | Previous/new value (`open`→`closed`, `closed`→`open`, or the Project status/column values GitHub reports). |
| `actor` | string or `null` | GitHub login. |
| `occurred_at` | string | UTC `YYYY-MM-DDTHH:MM:SSZ`. |

## Determinism

Two exports of the same `--since`/`--until`/`--repo` arguments over the same
`github.db` produce byte-identical text: every array has a fixed sort order,
`json.dumps(..., sort_keys=True, indent=2, ensure_ascii=False)` plus a trailing
newline, and there is no generation time. A repo with
`freshness.complete = false` (`--allow-incomplete`) includes its last sync time
and is therefore not reproducible by nature, like an incomplete
`snapshot.v1`.

## Exit codes

| Exit | Meaning |
|---|---|
| `0` | OK (stdout or `--output` atomically). |
| `1` | Repo not registered/excluded, no `github.db` or no repos to export. |
| `2` | Bad arguments (`--since`/`--until` not dates, `since > until`, malformed repo). |
| `3` | The period is not covered by the last GitHub sync of a requested repo; pass `--allow-incomplete` to export it marked `freshness.complete = false`. |

## JSON Schema

Machine-readable schema: [`activity.v1.schema.json`](activity.v1.schema.json).
