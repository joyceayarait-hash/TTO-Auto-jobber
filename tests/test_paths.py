from __future__ import annotations

from tiktok_auto import paths


def test_project_root_contains_pyproject():
    assert (paths.project_root() / "pyproject.toml").exists()


def test_config_path_resolves_to_existing_runtime_yaml():
    assert paths.config_path("runtime.yaml").exists()


def test_data_path_construction_is_under_project_root():
    p = paths.data_path("orders")
    assert p.parent == paths.project_root() / "data"
    assert p.name == "orders"


def test_resolve_from_root_preserves_absolute(tmp_path):
    assert paths.resolve_from_root(tmp_path) == tmp_path


def test_resolve_from_root_anchors_relative():
    assert paths.resolve_from_root("foo/bar") == paths.project_root() / "foo" / "bar"
