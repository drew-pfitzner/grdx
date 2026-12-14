"""Where projects live: GRDX_HOME → home.txt (Drew's build) → repo when run from source → ~/Documents/GRDX."""
import sys

from grdx import project


def test_home_order(tmp_path, monkeypatch):
    monkeypatch.setenv("GRDX_HOME", str(tmp_path / "env"))
    assert project._home() == tmp_path / "env"
    monkeypatch.delenv("GRDX_HOME")
    assert (project._home() / "grdx").is_dir()                  # from source: the repo folder
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(project.Path, "home", classmethod(lambda c: tmp_path / "user"))
    assert project._home() == tmp_path / "user" / "Documents" / "GRDX"   # installed copy
    (tmp_path / "home.txt").write_text(str(tmp_path / "drew") + "\n")
    assert project._home() == tmp_path / "drew"                 # Drew's build
