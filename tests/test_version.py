from tools.version import compare_versions, parse_version


def test_parse_version_accepts_fork_suffix() -> None:
    assert parse_version("9.9.0-fork") == (9, 9, 0)


def test_parse_version_defaults_missing_components() -> None:
    assert parse_version("9") == (9, 0, 0)
    assert parse_version("9.8") == (9, 8, 0)


def test_parse_version_rejects_non_version_prefix() -> None:
    assert parse_version("fork-9.9.0") == (0, 0, 0)


def test_fork_version_is_ahead_of_older_upstream() -> None:
    assert compare_versions("9.9.0-fork", "9.8.2") == 1
