"""hub.tmux.location: readable, privacy-aware place of a pane."""
from hub.config import masked_label
from hub.tmux.location import describe
from hub.tmux.model import PaneRaw
from hub.tmux.signals import SignalTracker


def _raw(path, host="local"):
    return PaneRaw(host=host, session="lab", window_index=0, window_name="w",
                   window_id="@1", pane_id="%1", pane_index=0, pid=1,
                   command="bash", path=path, title="", active=True, dead=False,
                   window_activity=0, width=80, height=24, content="")


def _home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return str(home)


def test_root_home_and_tmp(tmp_path):
    home = _home(tmp_path)
    assert describe("/", local=True, home=home) == "raíz del sistema"
    assert describe("/", local=False, home="/Users/u") == "raíz del sistema"
    assert describe(home, local=True, home=home) == "home"
    assert describe(home + "/", local=True, home=home) == "home"
    assert describe("/home/u", local=False, home="/Users/other") == "home"
    assert describe("/Users/u/", local=False, home="/Users/other") == "home"
    assert describe("/tmp", local=True, home=home) == "/tmp"
    assert describe("/tmp/scratch/deep", local=True, home=home) == "/tmp"
    assert describe("/tmp/scratch", local=False, home="/Users/u") == "/tmp"


def test_local_repo_found_upwards(tmp_path):
    home = _home(tmp_path)
    repo = tmp_path / "home" / "work" / "acme"
    (repo / ".git").mkdir(parents=True)
    nested = repo / "src" / "deep"
    nested.mkdir(parents=True)
    assert describe(str(nested), local=True, home=home) == "proyecto acme"
    assert describe(str(repo), local=True, home=home) == "proyecto acme"


def test_local_repo_with_git_file(tmp_path):
    home = _home(tmp_path)
    repo = tmp_path / "home" / "work" / "globex"
    repo.mkdir(parents=True)
    (repo / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    assert describe(str(repo), local=True, home=home) == "proyecto globex"


def test_local_folder_without_git_inside_and_outside_home(tmp_path):
    home = _home(tmp_path)
    one = tmp_path / "home" / "work"
    two = tmp_path / "home" / "work" / "notes"
    three = tmp_path / "home" / "work" / "notes" / "deep"
    for path in (one, two, three):
        path.mkdir(parents=True, exist_ok=True)
    assert describe(str(one), local=True, home=home) == "~/work"
    assert describe(str(two), local=True, home=home) == "~/work/notes"
    assert describe(str(three), local=True, home=home) == "carpeta deep"
    assert describe("/srv/elsewhere/scratch", local=True, home=home) == (
        "carpeta scratch")


def test_local_repo_outside_home(tmp_path, monkeypatch):
    import hub.tmux.location as location

    monkeypatch.setattr(location, "_TMP", "/__not_tmp__")
    home = _home(tmp_path)
    repo = tmp_path / "srv" / "widget"
    (repo / ".git").mkdir(parents=True)
    assert describe(str(repo / "app"), local=True, home=home) == "proyecto widget"


def test_remote_never_touches_disk(tmp_path, monkeypatch):
    import hub.tmux.location as location

    def boom(*args, **kwargs):
        raise AssertionError("remote path must not touch the disk")

    monkeypatch.setattr(location, "_find_project", boom)
    assert describe("/srv/app", local=False, home="/Users/u") == "carpeta app"
    assert describe("/Users/u/work/x/", local=False, home="/Users/u") == (
        "carpeta x")


def test_hide_project_names_masks_project_and_folder(tmp_path):
    home = _home(tmp_path)
    repo = tmp_path / "home" / "work" / "acme"
    (repo / ".git").mkdir(parents=True)
    assert describe(str(repo), local=True, home=home,
                    hide_project_names=True) == (
        "proyecto " + masked_label("acme", True))
    deep = tmp_path / "home" / "work" / "notes" / "deep"
    deep.mkdir(parents=True)
    assert describe(str(deep), local=True, home=home,
                    hide_project_names=True) == (
        "carpeta " + masked_label("deep", True))
    assert describe("/srv/acme", local=False, home="/Users/u",
                    hide_project_names=True) == (
        "carpeta " + masked_label("acme", True))


def test_empty_path_is_empty():
    assert describe("", local=True, home="/home/u") == ""
    assert describe("", local=False, home="/Users/u") == ""


def test_tracker_fills_location_and_blanks_it_when_private(tmp_path):
    home = _home(tmp_path)
    repo = tmp_path / "home" / "work" / "acme"
    (repo / ".git").mkdir(parents=True)
    tracker = SignalTracker(home=home, local_hosts={"local"})
    sig = tracker.update([_raw(str(repo), host="local")])["local/%1"]
    assert sig.location == "proyecto acme" and sig.private is False

    sig = tracker.update([_raw("/srv/app", host="far")])["far/%1"]
    assert sig.location == "carpeta app"

    tracker = SignalTracker(home=home, local_hosts={"local"},
                            denylist=["acme"])
    sig = tracker.update([_raw(str(repo), host="local")])["local/%1"]
    assert sig.private is True and sig.location == ""


def test_hide_project_names_masks_relative_home_segments(tmp_path):
    home = _home(tmp_path)
    one = tmp_path / "home" / "solo"
    two = tmp_path / "home" / "notes" / "deep"
    one.mkdir()
    two.mkdir(parents=True)
    assert describe(str(one), local=True, home=home,
                    hide_project_names=True) == (
        "~/" + masked_label("solo", True))
    assert describe(str(two), local=True, home=home,
                    hide_project_names=True) == (
        "~/" + masked_label("notes", True) + "/" + masked_label("deep", True))
