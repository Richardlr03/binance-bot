"""Which coins are money. Buying a coin with them is a purchase, and not a sale of the money."""

# Everything is valued in it, so by definition it is worth 1.
USDT = "USDT"

# Made to be worth one unit of a currency.
_STABLECOINS = """
    USDT USDC FDUSD BUSD TUSD USDP PAX DAI USDS USDSB SUSD USD1 USDE XUSD RLUSD BFUSD
    AEUR EURI IDRT BIDR BVND BKRW
"""
# Ordinary money that Binance trades, or that people often pay with there. Codes that a coin on
# Binance has as well, such as MNT and ERN, are left out.
_CURRENCIES = """
    USD EUR GBP CHF PLN CZK HUF RON SEK NOK DKK TRY UAH RUB KZT AUD NZD CAD MXN BRL ARS COP CLP PEN
    JPY KRW HKD SGD THB IDR MYR PHP VND INR PKR BDT AED ILS EGP ZAR NGN KES GHS
"""
MONEY = frozenset(_STABLECOINS.split()) | frozenset(_CURRENCIES.split())
