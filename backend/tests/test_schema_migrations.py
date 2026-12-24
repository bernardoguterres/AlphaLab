"""Tests for schema migration infrastructure.

Tests backward compatibility and version upgrade paths for strategy export schemas.
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from migrations.schema_migrations import (
    migrate_schema,
    is_version_supported,
    get_latest_version,
    create_minimal_v1_0_config,
    _apply_v1_0_defaults,
)
from strategy_schema import validate_strategy_export


class TestSchemaMigrations:
    """Test schema migration functions."""

    def test_latest_version(self):
        """Test latest version retrieval."""
        latest = get_latest_version()
        assert latest == "1.0"
        assert is_version_supported(latest)

    def test_migrate_unknown_version_raises(self):
        """Test that unknown schema version raises ValueError."""
        config = create_minimal_v1_0_config()
        config["schema_version"] = "99.0"

        with pytest.raises(ValueError, match="Unknown or unsupported schema version"):
            migrate_schema(config)


class TestV1_0BackwardCompatibility:
    """Test v1.0 schema backward compatibility."""

    def test_v1_0_applies_defaults_idempotent(self):
        """Test applying v1.0 defaults multiple times is idempotent."""
        config = create_minimal_v1_0_config()
        del config["safety_limits"]

        # Apply defaults twice
        migrated1 = _apply_v1_0_defaults(config.copy())
        migrated2 = _apply_v1_0_defaults(migrated1.copy())

        assert migrated1 == migrated2


class TestIntegrationWithPydantic:
    """Test migration integration with Pydantic validation."""

    def test_validate_with_auto_migrate_disabled(self):
        """Test validation with auto_migrate=False uses Pydantic defaults."""
        config = create_minimal_v1_0_config()
        del config["safety_limits"]

        # Pydantic should use default_factory for SafetyLimitsConfig
        schema = validate_strategy_export(config, auto_migrate=False)

        assert schema.schema_version == "1.0"
        # Pydantic default_factory should provide defaults
        assert schema.safety_limits.max_trades_per_day == 20


class TestCreateMinimalConfig:
    """Test minimal config creation utility."""

    def test_minimal_config_is_valid(self):
        """Test that minimal config passes Pydantic validation."""
        config = create_minimal_v1_0_config()

        # Should validate without errors
        schema = validate_strategy_export(config)

        assert schema.schema_version == "1.0"
        assert schema.strategy.name == "ma_crossover"
        assert schema.ticker == "SPY"


# ============================================================================
# Regression Tests
# ============================================================================


class TestRegressions:
    """Test for regression bugs in migrations."""

    def test_empty_safety_limits_gets_all_defaults(self):
        """Test that empty safety_limits dict gets all defaults."""
        config = create_minimal_v1_0_config()
        config["safety_limits"] = {}

        migrated = migrate_schema(config)

        assert migrated["safety_limits"]["max_trades_per_day"] == 20
        assert migrated["safety_limits"]["max_api_calls_per_hour"] == 500
        assert migrated["safety_limits"]["signal_generation_timeout_seconds"] == 5.0
        assert migrated["safety_limits"]["broker_degraded_mode_threshold_failures"] == 3
