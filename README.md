# crash-dedupe

**4,000 error reports. How many bugs?** crash-dedupe groups stack traces into distinct bugs, shows
which frames led to each merge, and lets you undo the wrong ones. It reads Python, Java and
JavaScript traces.

```console
$ pip install "crash-dedupe @ git+https://github.com/Hellblazer704/crash-dedupe"
$ crash-dedupe group app.log
35 stack traces, 9 distinct, 6 bugs

#1      19x  KeyError: 'hat'
             at examples/make_log.py:price
             4 variants (use --explain to see why)
#3       6x  ZeroDivisionError: division by zero
             at examples/make_log.py:discount
             maybe the same bug as #2, score 0.50
...
```

This is the bundled [example log](examples/app.log). The program behind it has three bugs. All
three are kept apart, and three near misses are flagged instead of merged.

By default, two traces are one bug if they have the same exception type and the same top three
frames. We trained a model to beat that rule. On crashes with a known cause it didn't, so the rule
is the default and the model is an option. All the numbers are below.

![Hidden against scattered crashes for five grouping methods](docs/tradeoff.png)

## The problem

One bug reached through five code paths gives five different stack traces. Group by the whole
trace and you triage the same bug five times. Group by the top frame only and unrelated bugs end up
together, so the second one goes unseen.

Error trackers make this choice for you and rarely say how often it is wrong. This project measures
both mistakes, separately:

- **Hidden**: the crash sits in a group where another bug is in the majority. Nobody will see it.
- **Scattered**: the crash is outside its bug's largest group. Somebody will triage it twice.

## What is in it

- **A library and command line** with no required dependencies.
- **A self-hosted service**: HTTP API, Redis Streams queue, workers, PostgreSQL, and a React page
  to review, split, merge and undo.
- **Three ways to compare traces**: the top-frames rule, TraceSim, and a small trained model.
- **Reasons you can read.** Every automatic merge stores its score and the frames both traces share.
- **Undo that is remembered.** After a split, a new trace that fits both halves equally well is
  not guessed into one of them. It becomes a suggestion.
- **An evaluation you can repeat**, including crashes whose true cause is known, because we
  [injected the faults ourselves](evaluation/faults/collect.py).

## Results

### Crashes with a known cause

We broke one `return` statement at a time in real Python packages, ran each package's own tests
and kept the tracebacks. The broken line is the true bug. Tests that fail anyway are left out.
Nine packages train the model, three pick its threshold, and these four were held out:

| Hidden / scattered | jinja2 | networkx | sqlparse | werkzeug | **Average** |
|---|---:|---:|---:|---:|---:|
| Whole trace | 5% / 89% | 2% / 78% | 9% / 88% | 2% / 51% | **4.2% / 76.4%** |
| **Type + top 3 frames (default)** | 8% / 40% | 2% / 45% | 10% / 22% | 2% / 28% | **5.4% / 33.9%** |
| Type + top frame | 13% / 20% | 9% / 42% | 29% / 5% | 3% / 10% | **13.4% / 19.0%** |
| TraceSim | 7% / 50% | 2% / 58% | 18% / 52% | 3% / 33% | **7.4% / 48.5%** |
| Our trained model | 5% / 64% | 3% / 50% | 11% / 47% | 2% / 28% | **5.1% / 47.2%** |

- **The simple rule wins here.** "Type + top 3 frames" hides about as few crashes as the model and
  scatters far fewer. A separate check we made with three small web apps in Python, Java and Node,
  not part of this repository, pointed the same way. That is why the rule is the default.
- The model hides fewer crashes than TraceSim, the published method it builds on, and scatters
  about as many.
- No method can do better on hidden crashes than the first row. There, different bugs left
  *identical* traces.
- The order in which crashes arrive matters. These are means over 20 random orders. A single order
  gave the model between 4.5% and 6.1% hidden, and between 44% and 50% scattered.
- An earlier model, trained on data with a mistake in it, scattered less (30.9%) and hid more (8.6%).
  [What went wrong](docs/design.md#a-mistake-in-our-own-data) is in the design notes.

### Real bug reports

NetBeans' public tracker has 65,417 reports with stack traces from 1998 to 2016. We replay them in
order and test on the last 20%: 11,581 distinct traces, of which 1,783 have an earlier report of
the same bug.

| | Best match is the right bug | Tells seen bugs from new ones (AUC) |
|---|---:|---:|
| Type + top frame | 0.550 | 0.647 |
| TraceSim | 0.508 | 0.685 |
| Our trained model | 0.555 | 0.729 |
| Same network, trained on NetBeans only | 0.562 | 0.739 |
| The same plus a siamese GRU encoder | 0.565 | 0.729 |

- Here the model finds the right bug about as often as the best simple rule, and is much better at
  knowing when a bug is new. If that matters most to you, install `crash-dedupe[model]` and use
  `--scorer model`, or `CRASH_DEDUPE_SCORER=model` for the service.
- **The labels are incomplete.** Reports with an *identical* trace carry the same bug label only
  22% of the time in this period, since many duplicates were never linked. Read any score on this
  data, ours included, as a comparison between methods and not as an accuracy.
- [Published results](https://arxiv.org/html/2412.14802v1) on this data reach 0.52 and 0.72. We
  prepare the traces differently, so those numbers and ours can't be compared directly.
- We scored three versions of the model on the held-out data. One trained on injected faults alone
  got 0.497 and 0.689 here. The one with the mistake in its data got 0.559 and 0.733.

### Speed

Four cores of an Intel Xeon at 2.30 GHz, 15 GB of memory, with PostgreSQL 16, Redis 7, the API, the
workers and the load generator all on that one machine.

| | |
|---|---:|
| Events the API accepts, 50 in a request | 4,000 to 4,400 per second |
| Time for such a request | 50% within 99 ms, 99% within 155 ms |
| Events stored, one worker | 1,470 per second |
| Events stored, three workers | 2,940 per second |

That load has 50,000 events with 500 distinct traces. New traces are the expensive part. In a
separate run with one connection and real NetBeans traces:

| Distinct traces in the project | 1,700 | 6,400 | 12,300 | 20,400 | 23,800 |
|---|---:|---:|---:|---:|---:|
| ms for a new trace | 6.3 | 9.4 | 10.2 | 11.4 | 8.4 |
| ms for a trace seen before | 0.21 | 0.23 | 0.23 | 0.23 | 0.18 |

Reproduce these with `benchmarks/load.py` and `benchmarks/growth.py`. They were measured with the
trained model, before its last retraining. The default rule does the same work except for the model.

## How it works

```mermaid
flowchart LR
  app[Your services] -->|POST /events| api[API<br>checks, then queues]
  api --> stream[(Redis stream)]
  stream --> worker[Workers]
  worker -->|known fingerprint| db[(PostgreSQL)]
  worker -->|new fingerprint| match[Find candidates<br>align and score]
  match -->|sure| db
  match -->|unsure| review[Suggestion]
  review --> db
  page[Triage page] <--> api
  api <--> db
```

1. **Normalise.** Line numbers, lambda numbers, proxy class names, bundle hashes and install paths
   are removed, and recursion is folded. The rest gives a fingerprint. Most events have a known one
   and stop here.
2. **Find candidates.** An inverted index returns up to 50 known traces that share the *rarest*
   frames of the new one.
3. **Score.** Each candidate is aligned with the new trace. Frames near the failure and rare in the
   project count for more, and the aligned frames are the reason you see. The default rule then
   gives 1 if the type and top three frames are equal, and 0.5 if only the type and top frame are.
   TraceSim uses the alignment itself. The model turns 17 features of the pair into a score.
4. **Decide.** The default merges at 1. From 0.5, it opens a new group and suggests the merge. The
   model merges at 0.96 and suggests from 0.48. That threshold is the one that scattered the least,
   on the validation packages, without hiding more than the rule does.

[docs/design.md](docs/design.md) explains the decisions, including what failed.

**Stack:** Python 3.11+, FastAPI, PostgreSQL, Redis Streams, NumPy, React and TypeScript. PyTorch
is needed only for training.

## Run the service

```bash
git clone https://github.com/Hellblazer704/crash-dedupe && cd crash-dedupe
export CRASH_DEDUPE_ADMIN_TOKEN=$(openssl rand -hex 16)
docker compose up -d --build --wait
python examples/send.py examples/app.log
```

Open <http://127.0.0.1:8000> and sign in with the token.

![A group with the frames that two variants share](docs/triage.png)

### Send events

Create a project. Its key can only send events, and is shown once:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/projects -H "Authorization: Bearer $CRASH_DEDUPE_ADMIN_TOKEN" \
  -H "Content-Type: application/json" -d '{"name": "shop"}'
```

Then, from your own code:

```python
import traceback, httpx


def report(error: Exception) -> None:
    event = {"trace": "".join(traceback.format_exception(error)), "release": "1.4.0"}
    httpx.post(
        "http://127.0.0.1:8000/api/v1/events",
        json={"events": [event]},
        headers={"Authorization": f"Bearer {PROJECT_KEY}"},
    )
```

Give each event an `event_id` if you retry. The same id is stored once.

| | |
|---|---|
| `POST /api/v1/events` | Send up to 500 events. 202 means queued, 503 means try again later |
| `GET /api/v1/projects/{id}/groups` | List bugs. Filter with `status` and `q`, order with `sort` |
| `GET /api/v1/groups/{id}` | One bug: its variants, the reason for each, recent events |
| `POST /api/v1/groups/{id}/split`, `/merge` | Change the grouping |
| `POST /api/v1/decisions/{id}/undo` | Undo a merge or split, automatic or not |
| `GET /api/v1/projects/{id}/suggestions` | Near misses, to accept or reject |
| `GET /metrics`, `/readyz`, `/healthz` | Operations |

The full reference is at `/docs` on a running server. Settings are the environment variables in
[config.py](src/crash_dedupe/service/config.py).

Without Docker, the service needs PostgreSQL, Redis and Node to build the web page. In a clone:

```bash
(cd ui && npm ci && npm run build)
pip install ".[service,model]"
crash-dedupe serve     # and, in another terminal: crash-dedupe worker
```

### Use it as a library

```python
from crash_dedupe import extract
from crash_dedupe.grouper import Grouper

grouper = Grouper()  # or Grouper(load_scorer("model")), from crash_dedupe.model
for trace in extract(open("app.log")):
    group = grouper.add(trace)
```

`crash-dedupe compare a.txt b.txt` tells whether two traces look like one bug, and why.

## Tests

```bash
pip install -e ".[service,model,dev]" && pytest
```

Tests that need PostgreSQL and Redis are skipped unless you point to them, as
[CONTRIBUTING.md](CONTRIBUTING.md) shows. Among them: workers killed with `kill -9` halfway through
a batch, six writers racing on the same new bugs, merges and undos racing with incoming events, and
a check that the shipped model hasn't become worse.

To repeat the evaluation, run these in order. The first command downloads 1.2 GB.

```bash
pip install -e ".[train,dev]" -r evaluation/faults/requirements.txt
python evaluation/netbeans.py data && python evaluation/replay.py data
python evaluation/faults/collect.py data/faults      # runs 16 test suites 61 times, about an hour
python evaluation/faults/train.py data               # writes the model
python evaluation/faults/score.py data/faults
```

## Trade-offs

- **Queue first, group later.** The API answers before an event is grouped, so a burst can't slow
  your services down. An event appears on the page a moment later.
- **At-least-once delivery with idempotent writes**, not exactly-once. A worker that dies after
  saving but before acknowledging causes a repeat, which the event id absorbs.
- **One lock per project for new traces.** Two workers can't open two groups for the same new bug.
  In return, new traces in one project are grouped one at a time. Known traces don't wait.
- **A simple default over a trained model**, because it did better where we know the right answer.

## Limits

- **The default rule can merge bugs that fail inside the same library.** Two JSON errors share their
  top three frames in Python's own `json` module, whoever called it, and become one bug. TraceSim
  and the model look further down. In the service you can split such a group.
- An accepted event is only in Redis until a worker saves it. With the bundled settings, a power
  cut can lose about the last second of events.
- The model has seen Python crashes from injected faults and Java bug reports. It has seen **no
  JavaScript**. There it relies on features that don't depend on the language, and nobody has
  measured how well that works.
- The model's scores bunch up near its threshold. On the validation packages, moving it by 0.01
  changed the scattered share by up to 13 points. `--threshold` sets it on the command line.
- One kind of injected fault (a `return` that gives `None`) is not all bugs. It produces many
  `TypeError`s and `AttributeError`s, and probably favours top-frame rules.
- Log prefixes are understood for `docker compose logs`, `kubectl logs --prefix`, with colours
  and timestamps. With other prefixes, traces may not be found.
- Minified JavaScript is grouped by its minified names. There is no source map support.
- Python exception groups are not parsed.
- One admin token, and no user accounts.
- Traces can contain private data. Nothing is scrubbed. See [SECURITY.md](SECURITY.md).

## Next

A rule that skips library frames, choosing the model on more packages, source maps, retention for old
events, an endpoint that accepts events from existing Sentry SDKs, and more kinds of injected faults.

## Credits

The alignment score is from [TraceSim](https://arxiv.org/abs/2009.12590) (Vasiliev et al., 2020).
The [NetBeans data](https://figshare.com/articles/dataset/netbeansstacktracesjson/14135003) was
published with [S3M](https://arxiv.org/abs/2103.10526) (Khvorov et al., 2021). Its page states no
licence, so this repository has a download script and none of the data. `tests/data` has tracebacks
that quote lines of [sqlparse](https://github.com/andialbrecht/sqlparse) (BSD licence).

[MIT licence](LICENSE)
