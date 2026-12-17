# Jev · When do costs reverse a paper trading result?

An early [simulation log](docs/strategy-iteration-log.md) records a more fundamental problem than trading costs. **28 of 35 stock positions lacked a quote at the last snapshot.** Treating missing prices as zero produced an apparent loss near USD 5,000. The [portfolio code](jev_trading/paper.py) now carries the last valid mark or falls back to cost basis. A flat chart can still hide stale data.

## A ranking you can reverse by hand

Consider two hypothetical crypto books with all positions closed. Gross results already include the spread. Apply the campaign’s low and retail assumptions to total traded value, counting both sides. All amounts are in simulated USD.

| Book | Gross profit | Traded value | Net at 15 bp | Net at 65 bp |
| --- | ---: | ---: | ---: | ---: |
| A | 60 | 10,000 | **45** | −5 |
| B | 30 | 2,000 | 27 | **17** |

Book A leads at low cost and loses to cash at retail cost. Book B’s smaller gross gain survives both assumptions. This arithmetic illustrates the comparison rule. It supplies no observed campaign result or evidence about live execution.

The [seven-day protocol](docs/EXPERIMENT.md) also requires beating a turnover-matched random book in both scenarios and positive retail-net changes in at least four daily windows. One random seed leaves uncertainty about how much the baseline varies.

## A two-unit example you can check offline

Suppose a paper book holds two units entered at 49, now marked at 50.
Gross profit is 2.00. With 0.10 in costs already recorded and a simulated
10 basis points to exit a position worth 100, net profit is **1.80**.
Reading the snapshot twice should give the same answer.

```sh
python3 -m unittest -v test_paper
```

The [tests](test_paper.py) use synthetic balances and Python 3.10+ only.
They also check that missing or non-finite quotes leave the last valid
mark intact. Without a usable quote for a symbol, the multi-symbol
[portfolio](jev_trading/paper.py) falls back to its cost basis for equity.
An unchanged mark can therefore mean stale data.

<details>
<summary>Campaign settings, baselines and strategy history</summary>

## Reconstruct a comparison

- Start with [the experiment definition](docs/EXPERIMENT.md) and
  [machine-readable configuration](jev_trading/data/experiment.json).
  The seven-day campaign uses separate stock and crypto processes,
  each with its own primary and comparison books.
- Follow a [Jev](https://openrouter.ai/~typesafe/jev-latest) decision from
  [the raw log format](logs/raw_decisions/README.md) into the paper books.
  Some variants share a model signal. The crypto residual strategy
  [has its own inputs](jev_trading/residual.py).
- Compare net marks with cash and the matching random book under the
  low and retail cost assumptions.
- Consult the [iteration log](docs/strategy-iteration-log.md) before
  comparing waves. Keep raw decisions append-only. A rule change belongs
  in a fresh campaign with separate ledgers, dates and assumptions.
  Record observations and the decision to keep, change or continue
  observing the experiment. The process draws on
  [autoresearch](https://github.com/karpathy/autoresearch).

## Read the campaign settings

The checked-in `G_net_fees_residual_7d` configuration starts each book
at $10,000 in simulated cash. The crypto primary is `exp_G_regime_mr`,
the stock primary is `exp_A_short`. Fees and slippage below are assumptions
from this experiment, expressed in basis points per side in addition to
crossing the quoted spread.

| Market | Low | Mid | Retail |
| --- | ---: | ---: | ---: |
| Crypto | 15 | 30 | 65 |
| Stock | 2.3 | 3.8 | 5.3 |

Only the low and retail scenarios count toward the success criterion.
For each review, separate observations, lessons and a `KEEP`, `CHANGE`
or `OBSERVE` decision. Preserve the original protocol and ledger files
when comparing a changed strategy with earlier runs.

</details>

<details>
<summary>Inspect the dashboard and distinguish offline checks from billable requests</summary>

`python3 dashboard/server.py` serves the [dashboard](dashboard/server.py)
on port 8787 by default. Read the campaign timestamps before interpreting
a chart. The archive can outlast the process that generated it.

For a separate test environment, create a virtual environment with
`python3 -m venv .venv`. The smoke modules use the Python standard library.
`python3 -m jev_trading.smoke --help` describes the available flags.

The optional smoke entry points [crypto](smoke_crypto.py) and
[stock](smoke_stock.py) fetch external prices and can make **billable
OpenRouter requests** using `OPENROUTER_API_KEY`. The [campaign script](scripts/start_campaign.sh)
also moves existing output and starts background jobs. Review the
configuration, provider costs and data retention plan before using them.
Neither the offline checks nor reading archived ledgers requires a key.

</details>
