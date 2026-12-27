<p align="center">
  <img src="docs/cover.svg" width="100%" alt="featurequake: Late data, retries and crashes. Does training still match serving?">
</p>

<p align="center">
  <a href="https://github.com/chiragdhunna/featurequake/actions/workflows/ci.yml"><img src="https://github.com/chiragdhunna/featurequake/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/cost-free%2C%20runs%20locally-2e7d32" alt="Free, runs locally">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-444" alt="MIT license"></a>
</p>

<p align="center"><a href="#results">Results</a> &nbsp;·&nbsp; <a href="#quick-start">Quick start</a> &nbsp;·&nbsp; <a href="#test-your-own-platform">Your platform</a> &nbsp;·&nbsp; <a href="#how-it-works">How it works</a> &nbsp;·&nbsp; <a href="#limits">Limits</a></p>

A model looks great in training and disappoints in production. Often the model is fine, and the live features are not the ones it was trained on.

**featurequake shakes a feature platform until that happens.** It sends random events with late arrivals, duplicates and crashes, checks every answer, and shrinks each failure to the shortest story that still shows it.

## Results

### Real Feast, version 0.69.0

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/results-dark.svg">
  <img src="docs/results-light.svg" width="100%" alt="Out of 40 random histories: incremental publishing lost data in 18 and leaked future data into training in 32. Full-range publishing lost nothing but still leaked in 32. Full range with the arrival filter had no anomalies.">
</picture>

With `materialize_incremental`, an event that arrives after the last run but happened before it is never served:

```text
LOST: serving never got a value that was published before
   publish to the online store
   event #3 for ann (happened 26 minutes before it arrived)
   publish to the online store
   the live model reads ann            -> gets nothing
```

By default, the training join also uses values that had not arrived yet at that moment, so the training data knows the future. **Two settings removed every anomaly in this test:** publish the full range with `materialize`, and pass `filter_by_created_timestamp=True` when building training data. Publishing the full range costs more on large tables.

This is documented behaviour rather than a crash. The point is that nothing warns you about it. Tested with local files and SQLite.

### Planted bugs

| Bundled platform | Histories with anomalies, out of 1,000 |
| --- | --- |
| No bugs | **0** |
| Skips events older than the last run | 353 lost |
| Last write wins, ignoring event time | 566 lost, 315 went backwards |
| Records success before finishing | 429 lost |
| Training ignores arrival time | 806 saw the future |

Full data, with a shortest story for each: [`results/bench.json`](results/bench.json).

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Everything runs on your computer, with no account and no cloud.

```sh
git clone https://github.com/chiragdhunna/featurequake.git
cd featurequake
uv sync --extra feast
uv run featurequake test feast-incremental --cases 10
uv run featurequake bench
```

Without `--extra feast` you get the bundled platforms only, which need no packages at all.

## Test your own platform

Write an adapter with five methods:

```python
# mine.py
class Mine:
    def ingest(self, event): ...  # store event.entity, event.value, event.happened, event.now
    def publish(self, now, crash): ...  # update the online store; stop partway if crash
    def read(self, entity, now): ...  # what the live model gets, or None
    def training(self, reads): ...  # what a training set contains for the same moments
    def close(self): ...
```

```sh
uv run featurequake test mine.py:Mine
```

It exits with 1 if it finds an anomaly. The [Feast adapter](src/featurequake/platforms.py) is a complete example. **Use a test copy, never production.**

## How it works

```mermaid
flowchart LR
    A[Random history<br>events, publishes, reads] --> B[Add faults<br>late, repeated, crashed]
    B --> C[Run it on<br>the platform]
    C --> D{Could a correct platform<br>have answered this?}
    D -->|yes| E[Next history]
    D -->|no| F[Remove steps while<br>it still fails]
    F --> G[Shortest story]
```

Every event carries a unique value, so each answer can be traced to one event. The checker knows nothing about the platform's internals. It reports four things:

- **Lost:** a value was published, but serving returns something older or nothing.
- **Backwards:** serving returned a value and later an older one.
- **Future:** training used a value that had not arrived at that moment.
- **Phantom:** a value that nobody sent.

Simple delay is not an anomaly. A value that has arrived but is not published yet is allowed to be missing.

## Limits

- It tests the latest value of one feature. Aggregates such as "orders in the last hour" are not covered.
- Actions run one after another, so races between simultaneous jobs are out of reach.
- A clean run is evidence, not proof. It covers only the histories that were tried.

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

CI runs these checks on Linux and Windows with Python 3.11 and 3.13, then builds the package and runs it in a clean environment. Pushing a `v*` tag publishes a GitHub release.

## License

[MIT](LICENSE) © 2026 Chirag Dhunna
