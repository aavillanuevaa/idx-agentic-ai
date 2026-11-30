"""MySQL query layer for rets_property / california_sold.

Reads credentials from the project .env (never hardcode them here, never
print them). Requires mysql-connector-python, which lives in idx/venv —
run this with idx/venv/Scripts/python.exe, not a bare `python`.
"""
import json
import os
from datetime import date, timedelta
from pathlib import Path

import mysql.connector
from mysql.connector import pooling

ENV_PATH = Path(__file__).resolve().parents[3] / ".env"


def load_env(path: Path = ENV_PATH) -> dict:
    """Minimal .env parser — stdlib only, no python-dotenv dependency."""
    env = {}
    if not path.exists():
        raise FileNotFoundError(f"No .env file at {path}")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip()
    return env


_pool = None


def get_pool():
    global _pool
    if _pool is None:
        env = load_env()
        _pool = mysql.connector.pooling.MySQLConnectionPool(
            pool_name="idx_pool",
            pool_size=5,
            host=env.get("MYSQL_HOST", "localhost"),
            user=env["MYSQL_USER"],
            password=env["MYSQL_PASSWORD"],
            database=env["MYSQL_DATABASE"],
        )
    return _pool


def query(sql: str, params: tuple = ()) -> list[dict]:
    conn = get_pool().get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return rows
    finally:
        conn.close()


# Whitelisted ORDER BY clauses — the sort key comes from user text, so it must
# never be pasted into SQL directly.
SORTS = {
    "price_asc": "L_SystemPrice ASC",
    "price_desc": "L_SystemPrice DESC",
    "newest": "YearBuilt DESC, L_SystemPrice ASC",
    "largest": "LM_Int2_3 DESC, L_SystemPrice ASC",
    "fresh": "DaysOnMarket ASC, L_SystemPrice ASC",
}


def _active_where(filters: dict) -> tuple[str, list]:
    """Shared WHERE clause for the search and the match count."""
    sql = " FROM rets_property WHERE L_Status = 'Active'"
    params: list = []
    if filters.get("city"):
        sql += " AND L_City = %s"
        params.append(filters["city"])
    if filters.get("maxPrice"):
        sql += " AND L_SystemPrice <= %s"
        params.append(filters["maxPrice"])
    if filters.get("beds"):
        sql += " AND L_Keyword2 >= %s"
        params.append(filters["beds"])
    if filters.get("baths"):
        sql += " AND LM_Dec_3 >= %s"
        params.append(filters["baths"])
    if filters.get("sqft"):
        sql += " AND LM_Int2_3 >= %s"
        params.append(filters["sqft"])
    if filters.get("type"):
        sql += " AND L_Type_ = %s"
        params.append(filters["type"])
    if filters.get("pool"):
        sql += " AND (PoolPrivateYN = '1' OR PoolPrivateYN = 'True' OR PoolPrivateYN = 'Y')"
    if filters.get("hasView"):
        sql += " AND (ViewYN = '1' OR ViewYN = 'True' OR ViewYN = 'Y')"
    if filters.get("maxHoa"):
        sql += " AND AssociationFee <= %s"
        params.append(filters["maxHoa"])
    return sql, params


def search_active_listings(filters: dict, page: int = 1, limit: int = 10,
                           sort: str = "price_asc") -> list[dict]:
    limit = max(1, min(limit, 50))  # safety rule: never more than 50 rows
    offset = (max(page, 1) - 1) * limit
    where, params = _active_where(filters)
    sql = """
        SELECT
            L_ListingID, L_DisplayId, L_Address, L_City, L_Zip,
            L_SystemPrice AS price, L_Keyword2 AS beds, LM_Dec_3 AS baths,
            LM_Int2_3 AS sqft, L_Type_ AS type, L_Status AS status,
            YearBuilt, AssociationFee, DaysOnMarket,
            PoolPrivateYN, ViewYN, PhotoCount,
            LA1_UserFirstName, LA1_UserLastName, LO1_OrganizationName
    """ + where
    sql += f" ORDER BY {SORTS.get(sort, SORTS['price_asc'])} LIMIT %s OFFSET %s"
    return query(sql, tuple(params + [limit, offset]))


def count_active_listings(filters: dict) -> int:
    where, params = _active_where(filters)
    return int(query("SELECT COUNT(*) AS n" + where, tuple(params))[0]["n"])


def get_sold_comps(city: str, months: int = 12) -> list[dict]:
    # CloseDate is a VARCHAR 'YYYY-MM-DD', so compare against ISO strings built
    # in Python. The upper bound drops junk future dates in the data (e.g. 2072).
    today = date.today()
    start = today - timedelta(days=round(months * 30.44))
    sql = """
        SELECT
            ListingKey, UnparsedAddress, City, CloseDate, ClosePrice,
            OriginalListPrice, ListPrice, DaysOnMarket,
            BedroomsTotal, BathroomsTotalInteger, LivingArea,
            PropertyType, PropertySubType, YearBuilt,
            ListAgentFullName, ListOfficeName, BuyerOfficeName
        FROM california_sold
        WHERE City = %s
          AND CloseDate BETWEEN %s AND %s
          AND PropertyType = 'Residential'
        ORDER BY CloseDate DESC
        LIMIT 50
    """
    return query(sql, (city, start.isoformat(), today.isoformat()))


if __name__ == "__main__":
    # Quick connectivity + row-count check:
    #   venv\Scripts\python.exe db.py
    rows = query(
        "SELECT "
        "(SELECT COUNT(*) FROM rets_property) AS rets_property_rows, "
        "(SELECT COUNT(*) FROM california_sold) AS california_sold_rows"
    )
    print(json.dumps(rows[0], indent=2))
