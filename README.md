[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/z2125099-ai/btc-scalp-grid/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/z2125099-ai/btc-scalp-grid/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# btc-scalp-grid

Long-only 1-minute scalp bot for the make.fun `btc-race-4h-20261201-1000`
competition: it trades Coinbase Wrapped BTC (cbBTC) against USDC on
1-minute on-chain bars, starting from $1,000 of paper money.

## How it works

The whole $1,000 is split into 8 equal sleeves of $125. Each sleeve owns
one reference price:

- **Sell** when the close rises 25 bps above its reference.
- **Buy back** when the close falls 25 bps below it, or after 30 bars out
  of the market (so a sleeve never sits in cash through a whole trend).

References are staggered by 10 bps per sleeve, so the sleeves trade one by
one as the price grinds instead of all at once. A pace rule keeps at least
one trade per 11 bars: when the trade count falls behind, one sleeve is
rotated (sold, then bought back on the next bar), so even a quiet 4-hour
race window clears the 20-trade guardrail.

All decisions use integer math on the bars the harness sends. The bot is
deterministic: no clock, no randomness, no files, no environment. A sell's
proceeds never fund a buy decided in the same reply — buys are capped by
the cash the account held when the batch arrived. Orders that the market
rejects are reconciled from the next batch's fills, so the sleeve books
always match the real position.

## Files

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the kit's protocol shim, copied verbatim.

## License

MIT. See `LICENSE`.
