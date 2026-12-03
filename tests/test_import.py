"""Tests for import and version of bond_intelligence package."""

import bond_intelligence


def test_package_importable():
    """Checks that the bond_intelligence package can be imported."""
    assert hasattr(bond_intelligence, "__version__"), (
        "Package has no __version__ attribute"
    )


def test_version_is_string():
    """Checks that the package version is a string."""
    assert isinstance(bond_intelligence.__version__, str), "Version must be a string"
    assert len(bond_intelligence.__version__) > 0, "Version must not be an empty string"


def test_version_not_empty():
    """Checks that the version is not empty."""
    assert bond_intelligence.__version__, "Version must not be empty"
