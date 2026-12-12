# Offline ISS bondization mapping — Sprint 03.1B.5

This slice maps synthetic ISS `coupons`, `amortizations` and `offers` blocks
into immutable `BondScheduleEvent` values. It is an offline adapter over parsed
payloads; it does not access MOEX, infer provider rights or store market data.

## Entry points

- `parse_iss_bondization_response()` accepts compact or extended synthetic JSON
  and treats each schedule block as optional;
- `BondizationTables` carries one or more parsed pages per block;
- `map_bondization_tables()` maps, deduplicates and validates the pages;
- `BondizationMappingContext` supplies provenance, an optional path-scoped
  `default_secid`, explicit amount/percent semantics and optional nominal
  reconciliation values.

## Event contract

`BondScheduleEvent` has `COUPON`, `AMORTIZATION` and `OFFER` types, optional
`amount`/`percent`, optional amount currency and source metadata. Amounts are
finite nonnegative `Decimal` values; percentage values remain source values and
are not converted to fractions. Zero is preserved and is not interpreted as
missing.

Coupon and amortization dates are required. An offer may use `0000-00-00`, which
maps to `event_date=None` rather than an invented date. Unknown offer dates are
kept as events and are not silently discarded.

## Candidate columns

The adapter recognises the following candidate aliases:

- coupon date/value/percent: `COUPONDATE`, `COUPONVALUE`, `COUPONPERCENT`;
- amortization date/value/percent: `AMORTDATE`, `AMORTVALUE`, `AMORTPERCENT`;
- offer date/value/percent: `OFFERDATE`, `OFFEREDVALUE`, `OFFERPERCENT`.

`PAYMENTDATE`, `DATE`, `VALUE`, `AMOUNT` and `PERCENT` aliases are accepted
where appropriate. If two populated aliases disagree, the row is rejected.
Populated amount or percent values require explicit confirmation in the
mapping context. The adapter never calculates a cash amount from a percentage.

## Pagination and consistency

The caller may pass the same parsed page more than once. Identical events with
the same `(source, SECID, event type, event date)` are emitted once. A
different amount/percent for that natural key raises a conflict instead of
silently choosing a page.

When `expected_amortization_total` is provided, known amortization amounts must
sum exactly to it. When `initial_nominal` is provided, the sum may not exceed
that nominal. If an expected total is supplied but no amounts are available,
verification fails explicitly. These checks do not assume that an incomplete
source schedule is a complete redemption schedule unless the caller supplies
the expected total.

## Limitations

The adapter does not calculate accrued interest, yield, tax, cash-flow signs or
investment return. It does not persist schedules or combine them with a live
instrument. Source-specific units and current MOEX column meanings remain
unverified until an authorized provider schema is available.
