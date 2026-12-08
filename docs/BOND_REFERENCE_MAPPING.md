# Bond reference mapping — Sprint 03.1B.2.2

Offline mapping of a candidate synthetic securities block to BondInstrument.
This is not verification of the current MOEX schema or a grant of data rights.

## Contract

ReferenceMappingContext supplies existing SourceMetadata and an explicit
as_of_date. The snapshot date describes applicability of the supplied fields,
not retrieval time. An inconsistent metadata.data_date is rejected. Retrieval
and other provenance are preserved. A newer snapshot is a distinct logical key;
persistence, corrections and instrument history are future storage tasks.

SECID is required, a nonblank string with no surrounding whitespace. ISIN,
SHORTNAME, FACEVALUE, FACEUNIT, COUPONPERCENT, ISSUEDATE, MATDATE and the
synthetic IS_ACTIVE field are optional. Existing domain validators check ISIN
syntax/checksum, positive nominal and maturity after issue. No identity or
activity is inferred from SECID, dates or name. Inactive instruments are kept.

Financial values must be JSON integers or finite Decimal, not bool, float or
numeric strings. FACEVALUE is the applicable nominal under the synthetic
contract. Coupon percent is converted to the domain annual fraction by exact
Decimal exponent adjustment, independent of ambient precision. Invalid extreme exponents are rejected
without modifying the caller's Decimal context or flags. A populated
COUPONPERCENT, FACEUNIT or IS_ACTIVE requires its corresponding explicit
caller confirmation. FACEUNIT must be a canonical currency code supplied by
the synthetic source, not inferred from settlement currency. IS_ACTIVE accepts
only JSON bool; it is not a verified MOEX field. Missing/null stay None; zero
coupon and false activity are preserved. Dates must be valid YYYY-MM-DD.

map_bond_instrument maps a row. map_bond_instruments maps a parsed securities
IssTable to an immutable tuple; a valid empty table gives an empty tuple.
SECID must exist even on empty pages. Duplicate logical keys fail explicitly,
including rows repeated across boards. No selection of a primary board is
inferred. Errors identify the zero-based row index; a failed page returns no
partial result. Cross-page deduplication and board selection are deferred.

## Acceptance

Synthetic tests cover exact coupon conversion, provenance, identifiers,
unknowns, invalid inputs, activity, dated snapshots and page atomicity.
No changes to existing domain models, daily mapper or parser. No network,
new dependencies, real market data, coupon schedules or storage.
