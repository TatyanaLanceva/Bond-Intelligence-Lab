# Bond Intelligence Lab - Architecture Documentation

## Overview

Bond Intelligence Lab is a research and analytics platform for fixed-income investments,
quantitative finance, portfolio optimization, and risk management. The platform provides
decision support and must not execute investment transactions automatically.

## Core Principles

### 1. Modular Monolith Architecture

The project follows a modular monolith pattern with clear separation of concerns:

- **Domain** - Financial calculations and domain models (pure Python, no DB/UI dependency)
- **Application** - Application services orchestrating domain operations
- **Infrastructure** - DuckDB, Parquet, file I/O, external adapters
- **Interfaces** - External API contracts and integration points
- **Configuration** - TOML/YAML configurable investment policies

### 2. Data Architecture: Bronze / Silver / Gold

Following the medallion architecture:

- **Bronze** - Preserve original source data with source and retrieval timestamps
- **Silver** - Validate schemas, normalize data types and identifiers, detect duplicates
- **Gold** - Produce validated analytical datasets with calculated financial metrics

### 3. Financial Calculations

- All monetary arithmetic uses `decimal.Decimal` where exact precision is required
- Financial calculations are transparent, documented, and independently testable
- Supported concepts: clean/dirty prices, accrued interest, coupon schedules,
  duration, convexity, YTM, credit spreads, XIRR and dated cash flows
- Do not calculate unsupported metrics when essential input data is missing
- Distinguish capital repayments from investment income

### 4. Investment Policy Configuration

- Policies must be configurable via TOML/YAML files
- Do not hardcode personal investment rules, portfolio limits, or risk preferences
- Validate configuration before use
- Keep actual policies and portfolio data outside the public repository
- Use synthetic examples for public documentation

### 5. Data Independence

- Domain layer is independent of database, file storage, and external APIs
- Financial core implemented in pure Python with `decimal` for monetary arithmetic
- DuckDB used for storage, aggregation, SQL analytics, and bulk data processing
- No target leakage or look-ahead bias in time-series handling

### 6. Testing Strategy

- Use pytest for automated testing
- Write unit tests for financial calculations
- Include edge cases and invalid inputs
- Use synthetic test data
- Keep tests independent of live external services
- Chronological validation for time-series data
- Separate training, validation, and test datasets

### 7. Dependencies

- Standard library Python for financial core
- Minimal build backend (setuptools)
- pytest and ruff for testing and quality
- Optional dev dependencies declared in pyproject.toml
- DuckDB and other analytical dependencies added incrementally

## Directory Structure

```
src/bond_intelligence/
  domain/       - Financial domain models
  application/  - Application services
  infrastructure/ - DuckDB, Parquet adapters
  interfaces/   - External API contracts
  config/       - TOML configuration management

tests/
  unit/         - Unit tests
  integration/  - Integration tests

configs/        - Demonstration configuration files
docs/           - Architecture documentation
  adr/          - Architecture decision records
.github/
  workflows/    - CI/CD pipelines
```

## Key Decisions (ADRs)

- ADR-001: Financial core independence from infrastructure (see docs/adr/001_financial_core_independence.md)
- ADR-002: TOML-based configuration management
- ADR-003: DuckDB for data storage and analytical queries
- ADR-004: Bronze/Silver/Gold data medallion architecture