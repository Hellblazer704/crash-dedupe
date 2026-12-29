# Design notes

What we decided, why, and what went wrong on the way. The README has the results.

## Grouping

### One pass, in order of arrival

Crash reports never stop coming, so a trace has to be placed when it arrives. We compare it with
known traces and join the group of the best match, or start a new group. Existing groups are never
merged automatically. A person who looked at a group yesterday finds the same traces in it today.

The price is that order matters. If two halves of a bug arrive before the trace that connects them,
they stay apart, and the evaluation averages over several random orders for this reason. Suggested
merges exist to repair it.

### The alignment, faster

TraceSim is an edit distance over frames. Inserting or deleting a frame costs its weight, and
substituting one frame for another costs the sum of both weights. That last rule matters:
substituting is never cheaper than deleting one frame and inserting the other. So the cheapest edit
script is the one that keeps the heaviest common subsequence, and

    score = (weight of the kept frames in both traces) / (weight of all frames in both traces)

We search for that subsequence directly. Only pairs of *equal* frames are visited, and a Fenwick
tree finds the best chain that ends before each pair. Two traces usually share few equal pairs, so
this skips most of the table that the textbook algorithm fills in. The kept frames are also the
explanation shown to the user, so there is no second algorithm that could disagree with the first.
A property test compares the result with the published edit distance on random traces.

### Rarity counts groups

A frame that is everywhere says little, so rare frames weigh more. At first we counted how many
*traces* contain each frame, as search engines do with documents. A concurrency test then failed in
a way that had nothing to do with concurrency: 24 variants of two bugs ended up in 14 groups.

The more variants a bug has, the more common its own frames become, and the less they count. The
bug pushes its own later variants away. Counting how many *groups* contain a frame fixes this. It
also means the counts change whenever signatures move between groups. The service subtracts what the
affected groups contribute, moves the signatures, and adds the contribution back. Tests compare the
stored counts with a full recount after races, merges, splits and undos.

Very young projects have the opposite problem. With four groups, a frame in three of them looks
common by accident. We therefore act as if 20 further groups without the frame had been seen.

## The model

### What we tried

| | Outcome |
|---|---|
| Network on pair features, trained on NetBeans | Good on NetBeans. On Python crashes it merged **nothing** |
| The same plus a siamese GRU encoder of the frames | No better on held-out NetBeans reports, and roughly 100 times slower to train per epoch |
| Pair features, trained on injected faults | Good on Python crashes, weaker on NetBeans than a simple rule |
| Pair features, trained on both | Better than TraceSim on both, close to the best on NetBeans. This is the model you can choose |

The first row is the reason the fault injection exists. On NetBeans alone the model looked finished.

### Why the model isn't the default

"Same exception type and same top three frames" was meant as the baseline to beat. On the held-out
Python crashes the model hides about as few crashes and scatters more. Before looking at further
data we agreed on a test: the rule becomes the default if it does as well or better on all three of
the web apps from our own review, in Python, Java and Node. It did. Those apps are small and share one design,
so this is modest evidence, but nothing we have with known causes points the other way.

The model stays as an option, because it is clearly better at telling new bugs from known ones on
NetBeans. The rule also has a weakness that our crashes hardly show: failures inside one library
function look the same, whoever called it.

### Learning from labels that are half right

In a bug tracker, "marked as a duplicate" can be trusted. "Not marked as a duplicate" can't:
NetBeans reports with an identical trace usually carry different bug labels. A model that trusts
both learns that even perfect matches are mostly different bugs, which explains the first row.

So each source teaches what it knows. For injected faults we know every answer, and the loss is a
choice between the candidates and "none of these, it is new". For NetBeans we use only reports that
have a linked duplicate, and only ask the model to rank the right candidate above the others.

### Choosing the threshold

A hidden bug is worse than a scattered one, but how much worse is a matter of taste. We avoid
picking a number out of the air. On three validation packages we take the threshold that scatters
least while hiding no more than "exception type + top 3 frames", the rule many people would write
themselves. TraceSim's threshold is chosen in the same way, so the comparison is fair.

### A mistake in our own data

When we reviewed the project, repeating the evaluation gave other numbers. Looking for the reason, we found four
faults in the way we collected crashes.

- **Tests that fail anyway.** A few tests failed without any fault. Their crashes were blamed on
  whichever line we had broken: 559 of 907 crashes for markdown, and all 60 for marshmallow.
- **Faults that never happened.** Marshmallow names one of its own classes in its pytest settings, so
  pytest imported it before our plugin could break anything. Those 60 crashes were one single trace
  with 60 different "bugs", and marshmallow is one of the packages that choose the threshold.
- **A time limit that was too short.** networkx gave 90 or 125 crashes, depending on the machine.
- **Too few orders.** With three random orders, one package's hidden share came out as 16%. The mean
  over twenty is 22%.

So a third of the validation data said nothing, and some training labels were wrong. We fixed the
collection, trained again with the same settings, chose the threshold by the same rule, and kept the
result. We did not go back to tune it once we had seen the held-out scores.

| Held-out crashes, hidden / scattered | |
|---|---:|
| Before, threshold 0.95 | 8.6% / 30.9% |
| After, threshold 0.96 | 5.1% / 47.2% |
| Type + top 3 frames | 5.4% / 33.9% |

The new model is more careful, and it loses to a simple rule on these crashes. We can't put all of the
change down to the mistake. With the corrected validation data, the old model would have passed the
same rule, with fewer scattered crashes there. Small changes in training move the scores near the
threshold, where most of the crashes are. Training several times and choosing on more validation
packages is the obvious next step.

`collect.py` now runs every suite without a fault first, stops if a module is missing, and stops if
a fault wasn't applied. The counts were the same when we repeated a package.

### No inference runtime

The first version ran the network with ONNX Runtime. That was 74 MB for three small matrix products,
and its current release starts telemetry code on import, which has no place in a tool people run to
keep crash data at home. It is now ten lines of NumPy. The export step checks that they give the
same answers as PyTorch.

## The service

### Events point at signatures, never at groups

A signature is one distinct normalised trace. Events refer to signatures, and signatures refer to
groups. Merging a group with a million events updates a few signature rows. An event that arrives
during the merge can't land in the wrong place, because it never names a group.

### Delivery

The API checks an event, adds it to a Redis stream and answers. A worker reads a batch, writes it
in one PostgreSQL transaction, and only then acknowledges it and deletes it from the stream.

- If a worker dies before the commit, another takes the messages over after 30 seconds.
- If it dies after the commit, the messages are handled again. The event id is the primary key, and
  counters move only for rows that were really inserted.
- If one event keeps failing, the batch is retried one event at a time. After five tries the event
  goes to a table of dead letters, where it can be retried by hand.

Since finished messages are deleted, the stream's length is the backlog. Beyond a limit the API
answers 503, which is better than letting Redis run out of memory with events in it.

### A deadlock we didn't expect

Workers take locks in one global order: project, events, signatures. That should rule deadlocks
out. The race test found one anyway.

Inserting an event takes a shared lock on its signature row, because of the foreign key. Two workers
that insert events for one signature both hold that shared lock. Each then ran `SELECT ... FOR
UPDATE` on the row to update its counters, and waited for the other's shared lock forever.

`FOR NO KEY UPDATE` is the right strength. It says that the key won't change, which is all the
foreign key cares about, so the two don't conflict. A plain `UPDATE` of a counter takes this lock
already. Our explicit lock was the stronger one.

### Undo

Every change is a decision with a list of moves: signature, from, to. Undoing reverses the moves,
as long as no later decision has moved the same signatures. If one has, the service says so and
asks for that one to be undone first. History is only ever added to.

A split, a rejected suggestion or an undone merge also records that two groups differ. When a new
trace matches one of them and the other is within 0.05, the service opens a new group and makes a
suggestion. Guessing there would risk joining what a person just separated.

## Things to know before you change it

- `normalize.py` decides fingerprints. A change there splits existing groups unless you migrate
  them, so raise `FINGERPRINT_VERSION`.
- `index.py` and `ingest.candidates` answer the same question in memory and in SQL. A test compares
  them.
- The features in `features.py` are part of the model. The loader refuses a model trained with
  other features.
