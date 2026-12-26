"""Developer defaults of the financial planning (stage FIN): behaviour only, never an amount of money.

Each value is labelled "developer default" and can be changed by the user (``FinanceSettings`` of a greenhouse entry);
the panel shows where a value comes from.
"""

from __future__ import annotations

#: Developer default: a reference price older than this many months is flagged "please check the price again".
PRICE_RECHECK_MONTHS = 12
#: Developer default: without a price forecast of the sensor, the plan uses the mean price of this many past days.
FORECAST_MEAN_DAYS = 7
#: Developer default: an Open Food Facts suggestion needs at least this many reports to be called a suggestion; fewer are
#: shown as "too few reports" (the coverage in Germany is thin).
OFF_MIN_REPORTS = 3
#: Developer default: page size of the one Open Food Facts request per suggestion (the newest reports first).
OFF_PAGE_SIZE = 100
#: Developer default: the longest wait for one answer of GENESIS or Open Food Facts (seconds).
FETCH_TIMEOUT_S = 30
