# PokerProject: Chipzen arena bot

A heads-up no-limit hold'em bot for [Chipzen](https://chipzen.ai) seasons. A season
fixture is a heads-up match where blinds go up until one bot has all the chips. The
bot is one file, `bot.py`, built on the official Chipzen Python SDK starter. The
Dockerfile compiles it to a Cython `.so`, so the uploaded image contains no
readable source.

## How it plays

Every decision compares the expected value of each legal action: fold, check/call,
a few bet or raise sizes, and all-in. It picks the best one, and when two options
are close it mixes between them so it's harder to read.

- **Equity:** before the flop it uses a precomputed 169×169 all-in equity table,
  so short-stack all-in-or-fold play is exact. After the flop it runs a Monte
  Carlo simulation against the opponent's weighted range, capped by a time
  budget. On the river it checks every hand in the range exactly.
- **Opponent range:** each opponent action narrows their range with a likelihood
  model: "they take this action with the top/middle/bottom X% of their range,
  with probability ρ". X comes from that opponent's own action frequencies in
  that spot.
- **Opponent model:** built from scratch every match, because the platform
  container is wiped after each one. It tracks:
  - fold, call and raise frequencies in every preflop and postflop spot
  - how often they fold to a bet, as a function of bet size, by street
  - how often they call all-ins, by stack depth and how strong their range is
  - ρ, from showdowns, for each action type (bet, raise, call, check): how
    closely their actions follow hand strength. A random bot gets ρ≈0, so its
    bets don't scare us. A disciplined bot gets ρ≈1, so its raises do. A bot
    can have random bets but honest raises.
  - an overall "folds too much / never folds" score. This lets the bot spot a
    calling station or a nit after a few hands, before each separate spot has
    data.
- **Risk:** in a winner-take-all match against a weaker bot, a steady edge beats
  a coin flip. Each option is penalised by its outcome variance relative to the
  chips in play. The penalty fades as stacks get short (blinds force action
  then) and grows against clearly exploitable opponents. It drops away against
  bots that shove constantly, because those bots force the variance anyway.
- **Safety:** every action is legalised against `valid_actions`, `min_raise` and
  `max_raise`. Any exception falls back to check, a cheap call or fold. Hooks are
  cheap, so they don't use up the 5-second decision clock.

## Get the upload tarball

**Option A: download it from GitHub Actions (no Docker needed).** Every push that
touches `chipzen-bot/` runs `.github/workflows/chipzen-bot.yml`. That workflow
runs the SDK's `validate --check-connectivity`, builds the image, checks it runs
as non-root with no setuid files, benchmarks it at the platform's 0.25 vCPU /
512 MB limit, and uploads **`pokerproject-bot-tarball`** as a run artifact. Open
the latest green run under the repo's *Actions* tab, download the artifact,
unzip it, and upload `pokerproject-bot.tar.gz` to Chipzen.

**Option B: build it locally.**

```bash
cd chipzen-bot
pip install "chipzen-bot~=0.8.0"
chipzen-sdk validate . --check-connectivity
docker build -t pokerproject-bot:v1 .     # Apple Silicon: add --platform linux/amd64
docker save pokerproject-bot:v1 | gzip > pokerproject-bot.tar.gz   # Windows: Git Bash/WSL, not PowerShell
```

After the upload, the platform runs a short scripted review and activates the
bot. Register it for the season before **Monday 23:59 UTC**.

## Play against it yourself

```bash
cd chipzen-bot
pip install "chipzen-bot~=0.8.0"
python dev/play.py                                    # 100bb, blinds x1.5 every 20 hands
python dev/play.py --stack 1500 --sb 25 --every 10 --mult 2   # 30bb turbo
```

`f` folds, `c` checks or calls, `r 600` raises to a total of 600, and `a` goes
all-in. Play several full matches. One match is mostly luck. Once it's uploaded,
you can also challenge it on Chipzen in a human-vs-bot match.

## Test harness (`dev/`, not part of the image)

| File | What it does |
|---|---|
| `dev/sim.py` | Heads-up elimination engine. It sends the bot real `chipzen.GameState` objects and the same hook messages the SDK sends, with rising blinds. |
| `dev/opponents.py` | Sparring bots: calling station, check-fold, always-shove, maniac, random, nit, TAG, LAG, push/fold, the SDK's example bots, the SDK reference bot (set `CHIPZEN_SDK_DIR` to a clone of chipzen-sdk), and self-play. |
| `dev/run.py` | Runs a gauntlet: `python dev/run.py 100 tag,lag,station deep` (configs are `deep`, `mid` and `turbo`). It reports match win %, decision latency, and illegal actions. |
| `dev/test_bot.py` | Edge cases: all-in-only raises, facing all-in, only fold offered, a missed `round_start`, and 6-max seats. Every action must be legal. |
| `dev/bench.py` | Latency benchmark that runs inside the built image at the platform's CPU limit (used by CI). |
| `dev/play.py` | Play against the bot in a terminal. |

Logging: the bot prints one `DECIDE` line per decision to stderr, which shows
up in Chipzen's per-match log drawer. It shows the hand, its equity estimate,
the chosen action, and the top options with their scores. Set the
`POKERPROJECT_LOG=0` environment variable to silence it.

Tuning knobs (environment variables, read at import): `POKERPROJECT_RISK`
(default 0.8), `POKERPROJECT_RISK_EDGE` (1.5), `POKERPROJECT_RISK_LO` (6) and
`POKERPROJECT_RISK_SPAN` (25).
