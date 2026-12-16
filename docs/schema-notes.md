# Schema notes: how the assistant uses the MLS data

Field-usage notes for the two MySQL tables in `idx_exchange`: which columns each feature
reads, and the data quirks that shaped the code. Column types are from the live database
(`SHOW COLUMNS`, recorded in `data/rag/sources/live_schema.md`).

| Table | What it holds | Columns (live) |
|---|---|---|
| `rets_property` | Active (and some inactive) listings | 126 (the handbook says "130+") |
| `california_sold` | Closed sales | 46 (the handbook documents fewer) |

## 1. Columns used, by feature

### rets_property

| Column | Type | Meaning | Used by |
|---|---|---|---|
| `L_ListingID` | varchar | MLS listing id | search results, recommendations (`--listing-id`), embedding index key |
| `L_Address`, `L_City`, `L_Zip` | varchar | Address, city, ZIP | search filter (`L_City`), cards, recommendation lookup by address, market stats by ZIP |
| `L_Status` | varchar | Listing status | every listing query filters `L_Status = 'Active'` |
| `L_SystemPrice` | int | List price | budget filter, sorting, recommendation price score, comp check |
| `L_Keyword2` | int | **Bedrooms** | beds filter, recommendation score |
| `LM_Dec_3` | decimal(4,1) | **Bathrooms** (half baths as .5) | baths filter |
| `LM_Int2_3` | int | **Living area, sq ft** | sq ft filter, "largest" sort, recommendation score, comp sq ft band |
| `L_Type_` | varchar | Property subtype (`SingleFamilyResidence`, `Condominium`, ...) | type filter, recommendation candidate pool |
| `PoolPrivateYN`, `ViewYN` | varchar | Yes/no flags | pool and view filters |
| `AssociationFee` | int | HOA fee | max HOA filter |
| `DaysOnMarket`, `PhotoCount`, `YearBuilt` | int | Listing details | cards, "newest" and "just listed" sorts |
| `L_Remarks` | mediumtext | Listing description (FULLTEXT index `ft_remarks`) | embedding text, keyword fallback for search by description |
| `ArchitecturalStyle` | varchar | Style list, e.g. `Bungalow,Craftsman` | embedding text, "why it matched" on cards |
| `CountyOrParish` | varchar | County | recommendation candidate pool (same county) |
| `LA1_UserFirstName`, `LA1_UserLastName`, `LO1_OrganizationName` | varchar | Listing agent and office | search results |

The core search fields use IDX's legacy names (`L_Keyword2`, `LM_Dec_3`, `LM_Int2_3`,
`L_SystemPrice`), which aren't in the Trestle/RESO documentation. The handbook's schema
table is indexed as a RAG source so the assistant can explain them.

### california_sold

| Column | Type | Meaning | Used by |
|---|---|---|---|
| `City`, `PostalCode` | varchar | Location | market stats by city or ZIP, comps by city |
| `CloseDate` | **varchar** `YYYY-MM-DD` | Sale date | time windows, monthly trend |
| `ClosePrice` | double | Sale price | median/average price, $/sq ft, comps |
| `ListPrice` | double | Price at contract | list-to-close ratio, % sold over asking |
| `LivingArea` | double | Sq ft | $/sq ft, comp sq ft band (±20%) |
| `DaysOnMarket` | bigint | Days to contract | median days on market |
| `PropertyType`, `PropertySubType` | varchar | `Residential` + subtype | residential-only filter, condo vs house comps |
| `ListingKey` | bigint | Listing id | sold comps lookup |

## 2. Data quirks and how the code handles them

| Quirk | Effect | Handling |
|---|---|---|
| `CloseDate` is a **varchar**, and some rows are dated in the future (e.g. 2072) | Date math in SQL is unreliable; junk rows would land in "recent" windows | Compare against ISO date strings built in Python, with an upper bound of today (`db.py`, `market_stats.py`) |
| Sold data ends in **Sep 2026** and covers about six months per city (Pasadena: 2026-03-18 to 2026-09-17) | "Last 6 months from today" finds almost nothing; year-over-year isn't possible | Comp windows end at the newest valid `CloseDate` (`comps.py`); market replies say the data range and skip year-over-year |
| Junk sale rows: `ClosePrice` under $10k, `LivingArea` under 200 sq ft, close/list ratios far from 1 | Wild $/sq ft and ratio values | Excluded; list-to-close only uses ratios between 0.5 and 1.5 |
| A few $20M–$50M sales | Averages are badly skewed | Medians reported first, averages alongside |
| Yes/no flags are varchar with mixed values (`'True'`, `'1'`, `'Y'`) | `= 'True'` alone misses listings | Pool and view filters accept all three |
| `L_ListingID` is varchar but `ListingKey` is bigint | The handbook join needs `CAST(r.L_ListingID AS UNSIGNED) = cs.ListingKey` | Comps match by city, subtype and sq ft instead of joining on the id |
| 0-bedroom listings (studios) exist | "Cheapest homes" searches start with studios | Expected; the beds filter (`only 3+ beds`) narrows them out |
| `ArchitecturalStyle` and `View` are comma-separated lists | Can't filter with `=` | Used as text in embeddings and on cards, not as SQL filters |
| Some addresses repeat the street suffix (e.g. "Cypress Ave Avenue") | Cosmetic | Shown as stored; recommendation lookup by address uses `LIKE` |
| `AssociationFeeFrequency` exists next to `AssociationFee` | The fee isn't guaranteed to be monthly | The HOA filter treats `AssociationFee` as monthly, as the handbook does |
| User text reaches SQL (city names, prices) | Injection risk | Every value is a `%s` parameter; sort keys come from a fixed whitelist (`SORTS` in `db.py`) |

## 3. Size limits

Every listing query returns at most 50 rows (`search_active_listings` clamps the limit;
sold comps use `LIMIT 50`). Replies show at most 5 listings and emails at most 10, so the
assistant never exports the datasets. `test_email_safety.py` checks these limits.
