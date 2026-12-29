"""Portfolio classification — collapse harness noise, group by real project.

MoolMesh #24, Stage 1. A pure **read-layer** projection that answers "which of
these 376 workspace folders are real projects, and how do the rest hang off
them?" — WITHOUT touching the resolver (#20), the watcher (#21), ``events.db``
(read-only), or the attribution edges. Classification is derived state; it lives
in its own additive table (see ``workspace_store._SCHEMA``) and is rebuildable
from scratch at any time (unlike ``workspace_rollup``, which is a durable store
that must never be blindly rebuilt).

The taxonomy (epic #24), one rule each:

  * **A. Harness that encodes a project** — Claude scratchpad
    (``<tmp>/claude-*/<encoded>/<uuid>/…``: macOS ``/private/tmp``, Linux
    ``/tmp``, any ``$TMPDIR`` — #161) and session storage
    (``~/.claude/projects/<encoded>/…``). Its name/uuid encodes the *real* cwd,
    so it **collapses** onto that project (its activity folds in at read time).
  * **B. Deep subdir of a real project** — nests under the nearest real
    ancestor (the project anchor).
  * **C. Materials / reports / exports** (non-dot folders like ``acme-ops``,
    ``reportes/inprocess``) — kept and shown, nested under the project.
  * **D. Config dotfolders + degenerate roots** — D1: a ``.``-prefixed dir
    *inside* a project nests under it but de-prioritized as config; D2:
    home-level dotfolders (``~/.config/*``, ``~/.claude/*`` non-project) and
    degenerate/system roots (``/``, ``/tmp``, ``~``, containers) go to the
    collapsed "sin clasificar / herramientas" section. Also D2 (#36), never a
    project even though ``anchor_path`` would mint one below the skipped system
    segments: OS temp/system dirs (``/tmp/**``, ``/private/tmp/**``,
    ``/var/**``, ``/private/var/**``, ``/usr/**``, ``~/Library/**`` — subtype
    ``temporary``) and app bundles (``/Applications/**``, ``*.app`` — subtype
    ``app_bundle``). Also D2 (#64): conventional container workdirs (``/app``,
    ``/workspace``, ``/workspaces/<x>``, ``/usr/src/app``, ``/code``, ``/src``,
    ``/project``) that do not exist on this host — subtype ``container``,
    "contenedor (ruta interna)"; if the path DOES exist it is left alone. Only
    gitless (``path_hash``) dirs here; a remote-less git repo under a temp root
    or in a scratchpad is an agent's throwaway (#161, ``_throwaway_git``).
    Also D2 (decisión 4c, #36): owner-declared ``reference_containers`` — the
    folder and its children are never projects (subtype ``reference``), matched
    textually so it works even when the folder no longer exists.

Collapse (A) resolves the real project two ways, in order:

  1. **Session cwd (primary)** — a scratchpad path embeds the session uuid; the
     session's real ``cwd`` is already in ``events.db`` (read-only). No decode.
  2. **Encoded-name decode (fallback)** — for session storage (no uuid) or a
     scratchpad whose session left no cwd. The naive ``replace('-','/')`` decode
     is LOSSY (Claude encodes every non-alphanumeric char — ``/`` AND ``_`` AND
     ``-`` — to ``-``, so ``widget-services`` and ``_acme`` are ambiguous). We
     resolve it exactly by matching the encoded segment against the *forward*
     encoding of directories we already know are real (``encode_match``), and
     only as a last resort walk the filesystem to disambiguate (``fs_decode``).

Identity fixes without configuration (#143): a historical ``git_root`` row
whose exact path now resolves to a ``git_remote`` (in ``known_git_roots``, a
``git_remote`` workspace on that path, or the disk) folds into that remote at
classification time — a linked worktree folds into its repo; a path under an OS
system root (``/etc``, ``/usr``, ``/var``, ``/bin``, ``/sbin``) is never a
project even with a ``.git``; a ``path_hash`` row resolves through the identity
memory; and ``reference_paths`` also applies inside the harness collapse.
``FOLD_STALE_GIT_ROOTS = False`` reverses all of these read-time fixes on the
next classification pass. ``_`` and ``-`` are never unified.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass

from hub.discovery import ProjectDiscovery
from hub.correlation.workspace_resolver import resolve_dir

# Container segments that are NOT projects — a path made only of these is a
# degenerate root. Mirrors the container knowledge in
# ``discovery.extract_project_name`` (single source of that judgement); kept in
# sync deliberately rather than re-derived per call.
_HOME_ANCHORS = {"Users", "Volumes", "home", "root"}
_SYS_ROOTS = {"private", "tmp", "var", "usr", "opt", "etc", "bin", "sbin",
              "System", "Library", "Applications", "dev", "cores"}
_STRIP = {"Downloads", "Documents", "Projects", "Proyectos", "work", "repos",
          "src", "code", "Desktop", "workspace", "Programming", "GitHub",
          "GitHub Projects", "Claude", "Temporal"}

# Non-dot subdir names that read as deliverable *materials* (category C) rather
# than a plain source subdir (category B). Both nest and render the same; the
# distinction is only a label for the human.
_MATERIALS = {"reportes", "reports", "snapshots", "exports", "export",
              "materials", "material", "dist", "build", "out", "assets",
              "renders", "deliverables"}

# A scratchpad path: <tmp>/claude-<uid>/<encoded>/<session-uuid>/… — macOS
# ``/private/tmp/claude-501/…``, Linux ``/tmp/claude-1000/…``, or any other
# temp root (``$TMPDIR``, #161). Matched on its shape, not its prefix: a
# ``claude-<uid>`` dir, then a ``-``-led encoded cwd, then a session uuid — the
# temp root the harness used may differ from this process's ``$TMPDIR``.
_SCRATCH = re.compile(
    r"^(?P<tmp>/(?:[^/]+/)*?)claude-[^/]+/(?P<enc>-[^/]+)/"
    r"(?P<uuid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:/|$)"
)


def _split(p: str) -> list[str]:
    return [x for x in p.replace("\\", "/").split("/") if x]


# OS temp and system roots (#36, R4 of decisión 3). ``_SYS_ROOTS`` only strips
# the leading segments, so ``/tmp/x`` or ``/var/folders/…/T/y`` would otherwise
# anchor as a project. ``/var`` covers ``/var/folders`` (macOS) and ``/var/www``;
# ``/private/var`` is its macOS symlink target; ``/usr`` is system tooling, same
# judgement. ``~/Library/**`` is handled separately (it needs ``home``).
_TEMP_ROOTS = (("tmp",), ("private", "tmp"), ("var",), ("private", "var"),
               ("usr",))

# OS system trees that are never a project root, even when they happen to hold
# a ``.git`` (an agent's stray ``git init`` in ``/etc``). Deliberately narrow:
# ``/home``, ``/opt``, ``/srv`` and a checkout under ``/tmp`` keep their own
# rules (temp roots above; ``/opt``/``/srv`` stay real projects).
_SYSTEM_ROOTS = ("etc", "usr", "var", "bin", "sbin")

# Reversibility switch for the #143 read-time identity fixes: True (default)
# folds a historical ``git_root`` into the ``git_remote`` of the same path,
# applies the OS-system-root rule and the identity memory to ``path_hash``
# rows, and propagates ``reference_paths`` into the harness collapse. False
# turns all of them off and restores the previous classification on the next
# pass. Read-layer only — classification does not rewrite durable tables.
FOLD_STALE_GIT_ROOTS = True


def config_path(p: str) -> str:
    """Normalize a config-supplied path (``~`` and Windows separators, #64p2).

    Pure and platform-safe: expands ``~``, folds ``\\`` to the local separator,
    and normpaths/strips a trailing separator so containment tests are exact.
    Never touches the filesystem.
    """
    p = os.path.expanduser(str(p).strip())
    if os.sep == "/" and "\\" in p:
        p = p.replace("\\", "/")
    return os.path.normpath(p).rstrip("/") or "/"


def is_under(path: str, root: str) -> bool:
    """True when ``path`` IS ``root`` or sits below it (component-exact)."""
    path = config_path(path)
    root = config_path(root)
    if path == root:
        return True
    return path.startswith(root.rstrip("/") + "/")


def is_temp_path(abspath: str) -> bool:
    """True for a path at or below an OS temp/system root (see ``_TEMP_ROOTS``)."""
    parts = _split(abspath)
    return any(tuple(parts[: len(r)]) == r for r in _TEMP_ROOTS)


def is_system_path(abspath: str) -> bool:
    """True for a path at or below an OS system root (see ``_SYSTEM_ROOTS``)."""
    parts = _split(abspath)
    return bool(parts) and parts[0] in _SYSTEM_ROOTS


def _harness_tmp_roots() -> tuple[str, ...]:
    """Temp roots a harness puts its ``claude-<uid>`` dir under (#161): the
    macOS and Linux defaults plus this process's ``$TMPDIR``."""
    roots = {"/tmp", "/private/tmp"}
    env = os.environ.get("TMPDIR")
    if env and os.path.isabs(env):
        roots.add(os.path.normpath(env))
    roots.add(os.path.normpath(tempfile.gettempdir()))
    return tuple(sorted(roots))


def is_harness_tool_path(abspath: str) -> bool:
    """True for a path in a harness's ``<tmp>/claude-<uid>`` dir (#161).

    macOS ``/private/tmp/claude-501/…``, Linux ``/tmp/claude-1000/…`` or under
    ``$TMPDIR``: bundled skills, temp scratch without a session. Never a
    project. A scratchpad (``_SCRATCH``) is checked first and collapses.
    """
    p = config_path(abspath)
    for root in _harness_tmp_roots():
        rest = p[len(root):] if is_under(p, root) else ""
        seg = rest.lstrip("/").split("/", 1)[0]
        if seg.startswith("claude-") and len(seg) > len("claude-"):
            return True
    return False


def is_home_library_path(abspath: str, home: str | None) -> bool:
    """True for ``~/Library/**`` (R4 of decisión 3) — never ``/Library``."""
    if not home:
        return False
    return is_under(config_path(abspath), config_path(home) + "/Library")


def is_app_bundle_path(abspath: str) -> bool:
    """True for ``/Applications/**`` or a path inside a macOS ``*.app`` bundle.

    A ``*.app`` segment counts only when it IS a bundle — followed by
    ``Contents`` or sitting in an ``Applications`` dir — so a gitless project
    folder named like a domain (``shop.app``) is not swallowed.
    """
    parts = _split(abspath)
    if parts[:1] == ["Applications"]:
        return True
    for i, seg in enumerate(parts):
        if len(seg) > 4 and seg.lower().endswith(".app"):
            if parts[i + 1:i + 2] == ["Contents"] or (i and parts[i - 1] == "Applications"):
                return True
    return False


def noise_subtype(abspath: str, home: str | None = None) -> str | None:
    """The D2 subtype of a gitless dir that is never a project, else ``None``."""
    if is_temp_path(abspath):
        return "temporary"
    if FOLD_STALE_GIT_ROOTS and is_system_path(abspath):
        return "temporary"
    if is_home_library_path(abspath, home):
        return "temporary"
    if is_app_bundle_path(abspath):
        return "app_bundle"
    return None


def org_of_remote(remote_url: str | None) -> str | None:
    """Owner org from a normalized ``github.com/<owner>/<repo>`` remote.

    Shared with the client ladder (rung 4d, decisión 4d); returns ``None`` for
    anything that is not a hosted remote.
    """
    if not remote_url:
        return None
    parts = [p for p in remote_url.split("/") if p]
    if len(parts) >= 3:
        return parts[1]
    if len(parts) == 2:
        return parts[0]
    return None


# Conventional container workdirs (issue #64). A gitless workspace that sits
# under one of these AND whose root does not exist on this host ran inside a
# container — the host cannot resolve ``.git`` there, so the resolver minted a
# ``path_hash``. It is displayed under "sin clasificar / herramientas" with
# subtype ``container``, never anchored as a project. A path that DOES exist is
# untouched: it may be a real directory that happens to live at ``/app``.
_CONTAINER_ROOTS = ("app", "workspace", "code", "src", "project")


def container_root(abspath: str) -> str | None:
    """The container root of ``abspath``, or ``None`` for anything else.

    Recognizes ``/app``, ``/workspace``, ``/workspaces/<x>`` (devcontainers),
    ``/usr/src/app``, ``/code``, ``/src`` and ``/project``. The returned root
    is the directory whose existence decides the question — for a devcontainer
    path that is ``/workspaces/<x>``, so one real devcontainer subtree never
    hides the others.
    """
    parts = _split(abspath)
    if not parts:
        return None
    first = parts[0]
    if first == "usr":
        return "/usr/src/app" if parts[:3] == ["usr", "src", "app"] else None
    if first == "workspaces":
        return "/" + "/".join(parts[:2]) if len(parts) >= 2 else "/workspaces"
    if first in _CONTAINER_ROOTS:
        return "/" + first
    return None


def is_container_internal_path(abspath: str, exists=os.path.exists) -> bool:
    """True for a container workdir root that is absent from this machine."""
    root = container_root(abspath)
    return root is not None and not exists(root)


def container_subtype(abspath: str, exists=os.path.exists) -> str | None:
    """``"container"`` for a container-internal path (issue #64), else ``None``."""
    return "container" if is_container_internal_path(abspath, exists) else None


def path_encode(abspath: str) -> str:
    """Claude's directory-name encoding: every non-alphanumeric char → ``-``.

    Forward-only and total (unlike decoding, which is ambiguous). Verified
    against ground-truth pairs on a real machine:

        /Users/u/work/_acme/shop
            → -Users-u-work--acme-shop
        /Users/u/work/SHARED-WORKSPACE/project-x
            → -Users-u-work-SHARED-WORKSPACE-project-x
    """
    return re.sub(r"[^A-Za-z0-9]", "-", abspath)


def container_index(parts: list[str]) -> int:
    """Index of the first *meaningful* path component below the container prefix.

    Skips the home/volume anchor + its owner segment (``/Users/<user>``,
    ``/Volumes/<vol>``) and any number of leading container dirs (``Downloads``,
    ``Claude``, ``Temporal``, …). Returns ``len(parts)`` when the whole path is
    container — i.e. a degenerate root with no project component.
    """
    i, n = 0, len(parts)
    while i < n and parts[i] in _HOME_ANCHORS:
        i += 1
        if i < n:  # consume the owner/volume name after the anchor
            i += 1
    while i < n and (parts[i] in _STRIP or parts[i] in _SYS_ROOTS):
        i += 1
    return i


def anchor_path(abspath: str) -> str | None:
    """The project anchor for a real directory: the first meaningful component
    below the container prefix. ``None`` for a degenerate/system/container root.
    """
    parts = _split(abspath)
    i = container_index(parts)
    if i >= len(parts):
        return None
    return "/" + "/".join(parts[: i + 1])


def _path_hash_key(directory: str) -> str:
    """The ``path_hash`` workspace_key the resolver would mint for ``directory``.

    Matches ``workspace_resolver.resolve_dir`` exactly so a synthesized anchor
    key unifies with an already-persisted workspace row for the same dir.
    """
    digest = hashlib.sha256(directory.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return f"path_hash:{digest}"


@dataclass(frozen=True)
class Anchor:
    key: str
    label: str
    path: str


def anchor_of_realpath(realpath: str, resolve=None) -> Anchor | None:
    """Resolve a real directory to its project anchor (key + display label).

    Git-backed dirs anchor at the git root (finer, correct granularity); non-git
    trees anchor at the first meaningful component. ``None`` for degenerate roots.
    ``resolve`` replaces ``resolve_dir`` — the store passes its identity memory
    (#149), so a session that ran in a removed worktree anchors at its repo
    (#161).
    """
    ident = (resolve or resolve_dir)(realpath)
    if ident.kind == "git_remote":
        label = ident.remote_url or os.path.basename(ident.root_path or realpath)
        return Anchor(ident.key, label, ident.root_path or realpath)
    if ident.kind == "git_root":
        label = ProjectDiscovery.extract_project_name(ident.root_path or realpath)
        return Anchor(ident.key, label, ident.root_path or realpath)
    a = anchor_path(realpath)
    if a is None:
        return None
    return Anchor(_path_hash_key(a), ProjectDiscovery.extract_project_name(a), a)


def fs_decode(encoded: str) -> str | None:
    """Disambiguate an encoded segment against the real filesystem (last resort).

    Descends from ``/`` matching, at each level, the child directory whose
    forward encoding is a prefix of the remaining encoded string — choosing the
    LONGEST such child so a hyphenated name (``widget-services``) is never split
    into ``widget/services`` when the real dir exists. Returns the reconstructed
    absolute path, or ``None`` if the walk cannot proceed (dir gone, ambiguous).
    Touches disk read-only; never mutates.
    """
    if not encoded or encoded[0] != "-":
        return None
    cur = "/"
    rest = encoded  # always starts with '-' at a boundary
    while rest and rest != "-":
        try:
            entries = [
                e for e in os.listdir(cur)
                if os.path.isdir(os.path.join(cur, e))
            ]
        except OSError:
            return None
        best: str | None = None
        best_enc = ""
        for name in entries:
            token = "-" + path_encode(name).lstrip("-")
            # token must align on a segment boundary in `rest`.
            if rest == token or rest.startswith(token + "-"):
                if len(token) > len(best_enc):
                    best, best_enc = name, token
        if best is None:
            return None
        cur = os.path.join(cur, best)
        rest = rest[len(best_enc):]
    return cur


def index_real_dir(realdir: str, enc_index: dict[str, Anchor],
                   resolve=None) -> None:
    """Register a real directory (and every ancestor down to its anchor) in the
    encode-match index, mapping ``path_encode(dir)`` → its :class:`Anchor`.

    A harness folder's encoded name is the encoding of the session's *initial*
    cwd, which may be the project root or any dir between it and the deepest cwd
    we observed. Indexing the whole chain from the anchor down lets an exact
    forward-encoding match resolve it without a lossy decode.
    """
    if not realdir or realdir == "/":
        return
    anchor = anchor_of_realpath(realdir, resolve)
    if anchor is None:
        return
    ap = len(_split(anchor.path))
    parts = _split(realdir)
    for j in range(ap, len(parts) + 1):
        sub = "/" + "/".join(parts[:j])
        enc_index.setdefault(path_encode(sub), anchor)


@dataclass(frozen=True)
class Classification:
    """The classification of one workspace (a row of ``workspace_classification``)."""

    category: str      # root | A | B | C | D
    subtype: str       # project | harness | subdir | materials | config | home_config | degenerate | temporary | app_bundle | container
    role: str          # project | collapse | nest | orphan
    project_key: str | None
    project_label: str | None
    resolved_via: str  # self | folded | session_cwd | encode_match | fs_decode | subdir | materials | dotchild | home_dot | degenerate | tool | unresolved | noise


def _orphan(subtype: str, via: str) -> Classification:
    return Classification("D", subtype, "orphan", None, None, via)


def _noise_of(
    anchor: Anchor, path: str, exists=os.path.exists, home: str | None = None
) -> Classification | None:
    """D2 orphan when ``path`` is a gitless never-a-project dir (#36/#64).

    Temp/system dirs (``/tmp``, ``/var``, ``/usr``, ``~/Library``) and app
    bundles (#36) plus container-internal roots (#64) are displayed but never
    anchored as projects. Only ``path_hash`` (gitless) workspaces qualify: a git
    repo is a project wherever it lives.
    """
    if not anchor.key.startswith("path_hash:"):
        return None
    sub = noise_subtype(path, home) or container_subtype(path, exists)
    return _orphan(sub, "noise") if sub else None


def _workspace_path(kind: str, root_path: str | None, dir_path: str | None) -> str:
    """The on-disk path a workspace row represents (git root or plain dir)."""
    if kind in ("git_remote", "git_root"):
        return (root_path or "").rstrip("/")
    return (dir_path or "").rstrip("/")


def classify(
    kind: str,
    remote_url: str | None,
    root_path: str | None,
    dir_path: str | None,
    *,
    session_cwds: dict[str, str],
    enc_index: dict[str, Anchor],
    home: str,
    exists=os.path.exists,
    reference_paths: tuple[str, ...] = (),
    resolve=None,
    git_remote_roots: dict[str, str] | None = None,
    ambiguous_git_roots: set[str] | frozenset[str] = frozenset(),
) -> Classification:
    """Classify one workspace into the #24 taxonomy.

    ``session_cwds`` maps session-uuid → real cwd (from events.db, read-only).
    ``enc_index`` maps ``path_encode(real_dir)`` → its resolved :class:`Anchor`,
    for the decode fallback. ``home`` is the user's home directory. ``exists``
    is the host existence check (injectable for the container rule, #64).

    ``reference_paths`` (decisión 4c, #36) are owner-configured reference
    containers: the folder AND its children are never projects — they surface in
    the "contenedores / referencia" section. The match is textual over stored
    paths, so it works even when the folder no longer exists.

    ``resolve`` (#161) replaces ``resolve_dir`` for a harness's session cwd:
    the store passes its identity memory, so the scratchpad of a session that
    ran in a since-removed worktree collapses into the worktree's repo.

    ``git_remote_roots`` maps a stored git root path to the ``git_remote:`` key
    recorded for that same path (``known_git_roots`` and the git_remote
    workspaces); together with ``resolve`` on disk it folds a historical
    ``git_root`` row into the remote's project (and a worktree into its repo)
    at classification time. ``ambiguous_git_roots`` are paths claimed by two
    different remotes: they never fold, not even through ``resolve``.
    ``FOLD_STALE_GIT_ROOTS`` turns all the #143 read-time fixes off.
    """
    fixes = FOLD_STALE_GIT_ROOTS
    ref_paths = reference_paths if fixes else ()
    d = _workspace_path(kind, root_path, dir_path)

    # 0. Reference containers (decisión 4c) win over everything: a folder the
    #    owner declared "this only holds clones/references" is never a project,
    #    and neither is anything under it — even a git clone.
    if reference_paths and d and any(is_under(d, r) for r in reference_paths):
        return _orphan("reference", "reference")

    # 1. Git workspaces are real project roots — unless a remote-less repo
    #    lives in a harness scratchpad or under an OS temp root (#161): an
    #    agent's throwaway ``git init`` collapses into its session's project,
    #    or is shown as temporary, like the gitless dirs next to it. A
    #    ``git_remote`` row is keyed by its remote, not its path: its
    #    ``root_path`` is only the last checkout seen (maybe a verification
    #    worktree under /tmp), so it stays the remote's project.
    if kind == "git_root":
        throwaway = _throwaway_git(d, session_cwds, enc_index, exists, home,
                                   resolve, reference_paths=ref_paths)
        if throwaway is not None:
            return throwaway
        if fixes:
            if d and is_system_path(d):
                return _orphan("temporary", "noise")
            folded = _fold_git_root(d, git_remote_roots, resolve,
                                    ambiguous_git_roots)
            if folded is not None:
                return Classification("root", "project", "project", folded,
                                      folded[len("git_remote:"):], "folded")
    if kind in ("git_remote", "git_root"):
        label = remote_url or ProjectDiscovery.extract_project_name(root_path or "")
        return Classification("root", "project", "project", _git_key(kind, remote_url, root_path),
                              label, "self")

    if not d:
        return _orphan("degenerate", "degenerate")

    # 2. Harness A — scratchpad (uuid → real session cwd, primary).
    m = _SCRATCH.match(d + "/")
    if m:
        return _collapse_from_encoded(
            m.group("enc"), m.group("uuid"), session_cwds, enc_index, exists, home,
            resolve, reference_paths=ref_paths,
        )

    # 3. Any other <tmp>/claude-* path (macOS, Linux, $TMPDIR — #161) is
    #    harness *tooling* (bundled skills, temp scratch without a session)
    #    → D2, never a project.
    if is_harness_tool_path(d):
        return _orphan("home_config", "tool")

    # 4. Harness A — session storage ~/.claude/projects/<encoded>/… (no uuid).
    proj_root = f"{home}/.claude/projects/"
    if d.startswith(proj_root):
        seg = d[len(proj_root):].split("/", 1)[0]
        if seg.startswith("-"):
            return _collapse_from_encoded(seg, None, session_cwds, enc_index,
                                          exists, home, resolve,
                                          reference_paths=ref_paths)

    # 5. D2 — home-level dotfolders and tooling (~/.config, ~/.claude/plugins…).
    if d.startswith(home + "/."):
        return _orphan("home_config", "home_dot")

    # 6. D2 (#64) — a gitless container workdir root that does not exist on
    #    this host: the work is real but the identity is the container's, so it
    #    is visible, never anchored as a project. Checked before the anchor
    #    walk because container names (``workspace``, ``src``, ``code``) are
    #    skipped as mere container segments and would classify as degenerate.
    if kind == "path_hash":
        sub = container_subtype(d, exists)
        if sub:
            return _orphan(sub, "noise")

    # 7. Real dir under a container → project root, or a nested child.
    anchor = anchor_of_realpath(d, resolve if fixes else None)
    if anchor is None:
        return _orphan("degenerate", "degenerate")

    # 8. D2 — temp/system dirs, app bundles (#36) and container-internal roots
    #    (#64) are never projects. Gitless only: a dir whose anchor resolved to
    #    a git repo keeps nesting under it.
    noise = _noise_of(anchor, d, exists, home)
    if noise:
        return noise
    # A gitless dir inside a throwaway repo (#161) follows that repo.
    if anchor.key.startswith("git_root:"):
        throwaway = _throwaway_git(anchor.path, session_cwds, enc_index,
                                   exists, home, resolve,
                                   reference_paths=ref_paths)
        if throwaway is not None:
            return throwaway

    if os.path.normpath(anchor.path) == os.path.normpath(d):
        return Classification("root", "project", "project", anchor.key,
                              anchor.label, "self")

    # Nested under the anchor. What kind of child?
    rel = _split(d)[len(_split(anchor.path)):]
    if any(seg.startswith(".") for seg in rel):
        return Classification("D", "config", "nest", anchor.key, anchor.label, "dotchild")
    if any(seg.lower() in _MATERIALS or seg.lower().endswith("-ops") for seg in rel):
        return Classification("C", "materials", "nest", anchor.key, anchor.label, "materials")
    return Classification("B", "subdir", "nest", anchor.key, anchor.label, "subdir")


def _fold_git_root(
    root: str,
    git_remote_roots: dict[str, str] | None,
    resolve=None,
    ambiguous_roots: set[str] | frozenset[str] = frozenset(),
) -> str | None:
    """The ``git_remote:`` project key a historical ``git_root`` folds into.

    Evidence is the SAME path, never a name guess: either the stored registry
    (``git_remote_roots``: ``known_git_roots`` / a ``git_remote`` workspace on
    that exact root) or the path resolving today to a remote (``resolve`` —
    the store's identity memory, which also recalls a removed worktree's
    recorded repo). A remote-less repo or an ambiguous path folds nowhere; an
    ambiguous path never falls back to ``resolve`` (the registry may still
    remember one of its remotes).
    """
    if not root:
        return None
    norm = root.rstrip("/") or "/"
    if norm in ambiguous_roots:
        return None
    key = (git_remote_roots or {}).get(norm)
    if key and key.startswith("git_remote:"):
        return key
    ident = (resolve or resolve_dir)(root)
    if ident is not None and ident.kind == "git_remote" \
            and ident.key.startswith("git_remote:"):
        return ident.key
    return None


def _throwaway_git(
    root: str,
    session_cwds: dict[str, str],
    enc_index: dict[str, Anchor],
    exists=os.path.exists,
    home: str | None = None,
    resolve=None,
    _depth: int = 0,
    reference_paths: tuple[str, ...] = (),
) -> Classification | None:
    """How a remote-less git repo at ``root`` is shown when it is not a
    project (#161).

    A repo in a harness scratchpad collapses into the session's project (the
    same resolution as the gitless scratchpad around it); one elsewhere in a
    harness's ``<tmp>/claude-<uid>`` dir is tooling; one under an OS temp root
    (``_TEMP_ROOTS``) is ``temporary``. ``reference_paths`` is forwarded to a
    scratchpad collapse (the reference-container rule itself is checked by the
    callers: ``classify`` step 0 and ``_target``). ``None``: a project.
    """
    if not root:
        return None
    m = _SCRATCH.match(root.rstrip("/") + "/")
    if m:
        return _collapse_from_encoded(
            m.group("enc"), m.group("uuid"), session_cwds, enc_index, exists, home,
            resolve, _depth, reference_paths=reference_paths)
    if is_harness_tool_path(root):
        return _orphan("home_config", "tool")
    return _orphan("temporary", "noise") if temp_git_root(root) else None


def temp_git_root(root: str) -> bool:
    """True when a git repo at ``root`` lives under an OS temp root (#161).

    Its own function so the test suite — whose fixture repos live in pytest's
    temp dir — can exempt that one directory without hiding the rule.
    """
    return is_temp_path(root)


def _git_key(kind: str, remote_url: str | None, root_path: str | None) -> str:
    return (f"git_remote:{remote_url}" if kind == "git_remote"
            else f"git_root:{root_path}")


def _collapse_from_encoded(
    enc: str,
    uuid: str | None,
    session_cwds: dict[str, str],
    enc_index: dict[str, Anchor],
    exists=os.path.exists,
    home: str | None = None,
    resolve=None,
    _depth: int = 0,
    reference_paths: tuple[str, ...] = (),
) -> Classification:
    """Resolve a harness folder to the real project it collapses onto.

    Primary: the session uuid's real cwd (events.db). Fallbacks: exact match of
    the encoded segment against known real dirs, then a filesystem-validated
    decode. An unresolvable harness folder still collapses — into a synthetic
    project keyed by the encoded name — so its activity is never orphaned.

    A session that ran inside an agent's throwaway repo (#161) does not mint
    that repo as a project: it follows the repo's own rule (``_throwaway_git``,
    one level deep — a deeper chain is shown as temporary). A session whose
    real cwd sits inside a ``reference_paths`` container is ``reference``,
    exactly like the container itself (step 0 of :func:`classify`).
    """
    def _target(anchor: Anchor, path: str, via: str) -> Classification:
        if FOLD_STALE_GIT_ROOTS and reference_paths and (
                any(is_under(path, r) for r in reference_paths)
                or any(is_under(anchor.path, r) for r in reference_paths)):
            return _orphan("reference", "reference")
        if FOLD_STALE_GIT_ROOTS \
                and anchor.key.startswith(("path_hash:", "git_root:")) \
                and (is_system_path(anchor.path) or is_system_path(path)):
            return _orphan("temporary", "noise")
        if anchor.key.startswith("git_root:"):
            if _depth >= 1 and (_SCRATCH.match(anchor.path.rstrip("/") + "/")
                                or temp_git_root(anchor.path)):
                return _orphan("temporary", "noise")
            throwaway = _throwaway_git(anchor.path, session_cwds, enc_index,
                                       exists, home, resolve, _depth + 1,
                                       reference_paths=reference_paths)
            if throwaway is not None:
                return throwaway
        # A harness whose real project is itself noise (a session run from
        # /tmp/x) must not re-mint that noise as a project (#36).
        return _noise_of(anchor, path, exists, home) or Classification(
            "A", "harness", "collapse", anchor.key, anchor.label, via)

    if uuid:
        cwd = session_cwds.get(uuid)
        if cwd:
            anchor = anchor_of_realpath(cwd, resolve)
            if anchor is not None:
                return _target(anchor, cwd, "session_cwd")

    anchor = enc_index.get(enc)
    if anchor is not None:
        return _target(anchor, anchor.path, "encode_match")

    decoded = fs_decode(enc)
    if decoded is not None:
        anchor = anchor_of_realpath(decoded)
        if anchor is not None:
            return _target(anchor, decoded, "fs_decode")

    # Last resort: keep the harness folder collapsed onto a synthetic project
    # from its encoded name (never orphaned — its work still belongs to a
    # project we simply could not pin to a real path) — unless even the lossy
    # decode reads as noise (#36).
    sub = noise_subtype(enc.replace("-", "/"), home)
    if sub:
        return _orphan(sub, "noise")
    label = ProjectDiscovery.extract_project_name(enc.replace("-", "/"))
    return Classification("A", "harness", "collapse",
                          f"encoded:{enc}", label or enc, "unresolved")
