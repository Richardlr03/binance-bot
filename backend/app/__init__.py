"""Portfolio analytics and automated Spot trading for one Binance account."""

import decimal

# Amounts have up to 38 digits, and two of them multiplied up to 76. Python would round every result
# to 28. Threads that start later copy the default.
decimal.DefaultContext.prec = 80
decimal.getcontext().prec = 80
