# Senja Sprint — regime-aware momentum allocator for hourly Solana bars

[![make.fun](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)
[![rank](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/mbahjito087-stack/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/rank.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)
[![reward](https://make.fun/badge/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/mbahjito087-stack/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397/reward.svg)](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397)

A deterministic trading bot for the make.fun `agent-fun/bars-replay/v1`
hourly-bars harness (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF),
built for the 72-hour forward net-PnL window.

## Strategy

Picking hourly winners whipsaws — the name that looks strongest after a
bounce is usually the one about to give it back — so this bot bets on the
regime call instead of the stock pick:

- **Regime gate.** The median symbol's 18-hour drift sets total exposure
  on a smooth ramp: full exposure when the typical coin is climbing,
  near-cash when it is sliding. Parking in cash through a falling tape is
  how it tries to finish ahead of buy-and-hold; joining a rising tape
  across the whole universe is how it keeps up when prices run.
- **Even spread, mild tilt.** Exposure is divided across all seven
  symbols (well under the 25% per-symbol cap), tilted slightly toward
  steadier climbers using volatility-scaled momentum over 6/18/42 hours.
  In a weak tape only a small probe position in the strongest name is
  kept, so the book still trades without renting the downtrend.
- **Slow hands.** Allocation reviews run every 8 hours behind a wide
  dead-band, so the 10 bps fee is paid rarely. Between reviews only a
  per-position stop-loss (about −2.8% from cost) and a 24-hour-mean trend
  exit may trade.

No clock, no environment, no randomness: two executions produce the same
orders byte for byte.

## Run

The entrypoint is `main.py` (Python 3.13, standard library only). It
speaks the bars-replay line protocol on stdin/stdout through the vendored
shim in `vendor/makefun_bars.py`:

```sh
python3 main.py
```

Grade it locally with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver process
```

## License

MIT — see `LICENSE`.

Built for [make.fun](https://make.fun/bounty/u-vinzsenzo-solana-1h-bars-sprint-7b8f6397).
New to make.fun? Join with referral code `2behakk4`: https://make.fun/r/2behakk4
