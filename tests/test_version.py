import tomllib
from pathlib import Path

import memorg


def test_version_matches_pyproject():
    """memorg.__version__ should match the version in pyproject.toml."""
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    with pyproject.open("rb") as f:
        expected = tomllib.load(f)["tool"]["poetry"]["version"]
    assert memorg.__version__ == expected
