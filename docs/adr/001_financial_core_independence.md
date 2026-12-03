# ADR-001: Financial core independence from infrastructure

## Status
Proposed

## Context

The Bond Intelligence Lab needs a financial calculation engine that can be independently
tested, verified, and replaced without dependency on specific database systems, file
formats, or external APIs. The domain layer must remain pure Python with no implicit
dependencies on DuckDB, Parquet, or any other storage format.

## Decision

### 1. Domain Layer Implementation

- All financial calculations are implemented in pure Python using the standard library
- `decimal.Decimal` is used for all monetary arithmetic where exact precision is required
- No use of pandas, numpy, or other third-party numeric libraries in the domain module
- Calculations are independent of any database schema or file format

### 2. DuckDB Usage Policy

DuckDB is permitted for the following purposes only:

- **Storage**: Persisting bond data, cash flow schedules, and calculated metrics
- **Aggregation**: Bulk processing of large datasets where Python performance would be inadequate
- **SQL analytics**: Complex query operations that benefit from DuckDB's vectorized engine
- **Gold layer production**: Generating analytical datasets from Silver layer data

DuckDB is NOT used for:

- Core financial calculations (these remain in Python domain layer)
- Data type validation (handled in Silver layer with Python schemas)
- Business rule enforcement (domain layer responsibility)

### 3. Interface Boundaries

The following interfaces enforce independence:

```python
# Domain functions accept/return pure Python types
def calculate_yield_to_maturity(
    face_value: Decimal,
    coupon_rate: Decimal,
    price: Decimal,
    maturity: date,
    settlement_date: date,
) -> Decimal:
    """Calculate YTM - pure Python, no DB dependency."""
    ...


def calculate_clean_price(
    face_value: Decimal,
    coupon_rate: Decimal,
    accrued_interest: Decimal,
    dirty_price: Decimal,
) -> Decimal:
    """Calculate clean price - pure Python, no DB dependency."""
    ...
```

### 4. Configuration Independence

Investment policies are TOML/YAML configurable without code changes:

```toml
# configs/strategy.example.toml
[risk_limits]
max_duration_years = 10
max_credit_spread_basis_points = 500
```

Policy changes require configuration file updates, not code modifications.

## Consequences

### Positive

- Domain calculations are fully unit-testable without DuckDB or any external dependency
- Swapping DuckDB for PostgreSQL or other databases affects only infrastructure layer
- Financial formulas are transparent and independently verifiable
- No lock-in to specific numeric libraries for core calculations

### Negative

- Some calculations may be slower than equivalent numpy/pandas operations on massive datasets
- Bulk data processing requires DuckDB (or similar) as a separate layer
- Developers must remember to implement calculations in both domain (Python) and
  infrastructure (DuckDB SQL) when needed for different use cases

## Related ADRs

- ADR-002: TOML-based configuration management
- ADR-003: DuckDB for data storage and analytical queries
- ADR-004: Bronze/Silver/Gold data medallion architecture