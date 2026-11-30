# IDX MLS Database Schema Reference (rets_property and california_sold)

Source: IDX Exchange AI Agentic Engineer Intern Handbook, "Data Schema Reference" (pages 4–6). Both tables live in the same MySQL schema (boxgra5_cali). They join on rets_property.L_ListingID = california_sold.ListingKey, or on city + postal code for market-level analysis.

## Overview of the two tables

- rets_property — active California MLS listings. 130+ fields including listing remarks, photo URL arrays (Cotality/Trestle CDN), agent contact info, HOA details, architectural style, parcel numbers and timestamp history. The live search and discovery table. Many core search columns use IDX's own legacy L_ / LM_ names rather than RESO names.
- california_sold — sold, leased and closed transactions across California, 2021–2025. 46 fields covering close price, days on market, agent names, coordinates, property type and key physical attributes. The historical comps and market analytics table. Its columns use RESO-standard (Trestle) names.
- Key join pattern: JOIN rets_property r ON CAST(r.L_ListingID AS UNSIGNED) = cs.ListingKey — or match on city + postal code for market-level analysis.

## california_sold — list of columns

california_sold columns documented in the handbook: ListingKey, ClosePrice, CloseDate, OriginalListPrice, ListPrice, DaysOnMarket, PropertyType, PropertySubType, LivingArea, LotSizeAcres, LotSizeSquareFeet, BedroomsTotal, BathroomsTotalInteger, YearBuilt, City, PostalCode, Latitude, Longitude, UnparsedAddress, ListAgentFirstName, ListAgentLastName, ListAgentFullName, BuyerAgentFirstName, BuyerAgentLastName, ListOfficeName, BuyerOfficeName, PoolPrivateYN, ViewYN, FireplaceYN, NewConstructionYN, GarageSpaces, AssociationFee, SubdivisionName, HighSchoolDistrict, ListingContractDate, PurchaseContractDate.

## california_sold — column definitions

- ListingKey (BIGINT): unique listing identifier — joins to rets_property.L_ListingID
- ClosePrice (DOUBLE): final sale/close price
- CloseDate (VARCHAR): date the transaction closed (YYYY-MM-DD format)
- OriginalListPrice (DOUBLE): original asking price when first listed
- ListPrice (DOUBLE): list price at time of contract
- DaysOnMarket (BIGINT): days from listing to contract
- PropertyType (VARCHAR): Residential, Land, ResidentialLease, CommercialSale, etc.
- PropertySubType (VARCHAR): SingleFamilyResidence, Condominium, Duplex, etc.
- LivingArea (DOUBLE): finished living area in square feet
- LotSizeAcres (DOUBLE): lot size in acres
- LotSizeSquareFeet (DOUBLE): lot size in square feet
- BedroomsTotal (DOUBLE): number of bedrooms
- BathroomsTotalInteger (DOUBLE): number of bathrooms
- YearBuilt (DOUBLE): year the property was built
- City (VARCHAR): city of the property
- PostalCode (VARCHAR): ZIP code
- Latitude (DOUBLE): geographic latitude
- Longitude (DOUBLE): geographic longitude
- UnparsedAddress (VARCHAR): full street address
- ListAgentFirstName (VARCHAR): list agent first name
- ListAgentLastName (VARCHAR): list agent last name
- ListAgentFullName (VARCHAR): list agent full name
- BuyerAgentFirstName (VARCHAR): buyer agent first name
- BuyerAgentLastName (VARCHAR): buyer agent last name
- ListOfficeName (VARCHAR): listing brokerage name
- BuyerOfficeName (VARCHAR): buyer brokerage name
- PoolPrivateYN (VARCHAR): private pool (True/False/empty)
- ViewYN (VARCHAR): has view (True/False/empty)
- FireplaceYN (VARCHAR): has fireplace (True/False/empty)
- NewConstructionYN (VARCHAR): new construction (True/False)
- GarageSpaces (DOUBLE): number of garage spaces
- AssociationFee (DOUBLE): monthly HOA fee
- SubdivisionName (VARCHAR): subdivision / community name
- HighSchoolDistrict (VARCHAR): school district name
- ListingContractDate (VARCHAR): date the listing was entered (YYYY-MM-DD)
- PurchaseContractDate (VARCHAR): date the offer was accepted

## rets_property — list of documented columns

rets_property columns documented in the handbook: id, L_ListingID, L_DisplayId, L_Address, L_City, L_Zip, L_Class, L_Type_, L_Keyword2, LM_Dec_3, L_SystemPrice, LM_Int2_3, L_Keyword1, LMD_MP_Latitude, LMD_MP_Longitude, L_Status, L_Remarks, L_Photos, LA1_UserFirstName, LA1_UserLastName, ListAgentEmail, ListAgentDirectPhone, LO1_OrganizationName, ListingContractDate, YearBuilt, SubdivisionName, AssociationFee, AssociationAmenities, DaysOnMarket, PoolPrivateYN, FireplaceYN, ViewYN, View, LotSizeAcres, LotSizeSquareFeet, PreviousListPrice, StandardStatus, CountyOrParish, ParcelNumber, Cooling, Heating, ArchitecturalStyle, PhotoCount, ModificationTimestamp. (The full table has 130+ fields.)

## rets_property — legacy IDX search fields (not in the Trestle/RESO documentation)

- id (INT PK): auto-increment primary key
- L_ListingID (VARCHAR): MLS system listing ID — joins to california_sold.ListingKey
- L_DisplayId (VARCHAR): human-readable MLS number shown on portals
- L_Address (VARCHAR): full street address
- L_City (VARCHAR): city — indexed for fast city-based queries
- L_Zip (VARCHAR): postal code — indexed
- L_Class (VARCHAR): property class: Residential, CommercialSale, Land, etc.
- L_Type_ (VARCHAR): subtype: SingleFamilyResidence, Condominium, etc. — indexed
- L_Keyword2 (INT): bedrooms total
- LM_Dec_3 (DECIMAL(4,1)): bathrooms total (supports half-baths, e.g. 2.5)
- L_SystemPrice (INT): current list price (search/display price)
- LM_Int2_3 (INT): approximate finished square footage
- L_Keyword1 (VARCHAR): lot size (string, often in sq ft or acres)
- LMD_MP_Latitude (DECIMAL(18,15)): geo latitude — high precision
- LMD_MP_Longitude (DECIMAL(19,15)): geo longitude — high precision
- L_Status (VARCHAR): listing status: Active, Pending, Withdrawn, etc.
- L_Remarks (MEDIUMTEXT): full listing description — FULLTEXT indexed (ft_remarks)
- L_Photos (LONGTEXT): JSON array of Cotality/Trestle photo URLs
- LA1_UserFirstName (VARCHAR): listing agent first name
- LA1_UserLastName (VARCHAR): listing agent last name
- LO1_OrganizationName (VARCHAR): listing office / brokerage name

## rets_property — RESO-named fields

- ListAgentEmail (VARCHAR): listing agent email address
- ListAgentDirectPhone (VARCHAR): listing agent direct phone
- ListingContractDate (DATE): date the listing agreement was signed
- YearBuilt (INT): year the property was constructed
- SubdivisionName (VARCHAR): subdivision or community name
- AssociationFee (INT): monthly HOA fee in dollars
- AssociationAmenities (TEXT): HOA amenities: Golf, Pool, Tennis, etc.
- DaysOnMarket (INT): days on market at time of data pull
- PoolPrivateYN (VARCHAR): private pool present (True/False)
- FireplaceYN (VARCHAR): fireplace present (True/False)
- ViewYN (VARCHAR): has a notable view (True/False)
- View (VARCHAR): view description: Mountains, Ocean, GolfCourse, etc.
- LotSizeAcres (DECIMAL(10,4)): lot size in acres
- LotSizeSquareFeet (DECIMAL(14,2)): lot size in square feet
- PreviousListPrice (DECIMAL(12,0)): prior list price — enables price reduction analysis
- StandardStatus (VARCHAR): RESO standard status: Active, Pending, Closed
- CountyOrParish (VARCHAR): county name (e.g., Riverside, Los Angeles)
- ParcelNumber (VARCHAR): assessor parcel number (APN)
- Cooling (VARCHAR): cooling system type
- Heating (VARCHAR): heating system type
- ArchitecturalStyle (VARCHAR): architectural style: Modern, Ranch, Mediterranean, etc.
- PhotoCount (INT): number of listing photos available
- ModificationTimestamp (DATETIME): last modification timestamp for incremental sync
