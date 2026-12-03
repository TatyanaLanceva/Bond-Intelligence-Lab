"""Tests for TOML configuration loading."""

import pathlib
import tomllib


def test_strategy_example_toml_loadable():
    """Checks that configs/strategy.example.toml can be loaded via tomllib."""
    config_path = (
        pathlib.Path(__file__).parent.parent / "configs" / "strategy.example.toml"
    )
    assert config_path.exists(), f"Configuration file not found: {config_path}"

    with open(config_path, "rb") as f:
        config = tomllib.load(f)

    # Checks that the config contains expected keys
    assert "strategy" in config, "Config must have [strategy] section"
    assert "name" in config["strategy"], "Config must have name parameter"
    assert config["strategy"]["name"] == "demo_bond_strategy", (
        "Strategy name must be demo_bond_strategy"
    )
