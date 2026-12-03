"""Tests for architectural module importability."""

import bond_intelligence.application
import bond_intelligence.config
import bond_intelligence.domain
import bond_intelligence.infrastructure
import bond_intelligence.interfaces


def test_domain_module_importable():
    """Checks that the domain module is available for import."""
    assert bond_intelligence.domain is not None


def test_application_module_importable():
    """Checks that the application module is available for import."""
    assert bond_intelligence.application is not None


def test_infrastructure_module_importable():
    """Checks that the infrastructure module is available for import."""
    assert bond_intelligence.infrastructure is not None


def test_interfaces_module_importable():
    """Checks that the interfaces module is available for import."""
    assert bond_intelligence.interfaces is not None


def test_config_module_importable():
    """Checks that the config module is available for import."""
    assert bond_intelligence.config is not None
