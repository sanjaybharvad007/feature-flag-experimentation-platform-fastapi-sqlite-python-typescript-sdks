# Design notes

## Why evaluation is local

A flag check sits on the hot path of every request, sometimes dozens of times. A network call per check
would add a millisecond each and make the flag service a dependency of every page. So the service ships
the whole ruleset to each SDK, and the SDK decides alone. The service is needed to change flags and to
collect data, not to serve them.

The cost is that every SDK is a second implementation of the evaluation logic, and all of them must agree.
That is why the rules are deliberately small (eleven operators, no regular expressions, no arithmetic) and
why the test vectors exist.

## What "agree" has to mean

Agreement on the variant is not enough. Two SDKs that return the same variant for different reasons will
diverge the next time someone edits the flag. The cross-language test compares the variant, the reason
string and the in-experiment flag.

## The exposure

An exposure is the fact "this user was shown this variant of this flag for the first time". Analysis is
done over exposed users only, and each user counts once. Three rules follow:

* Only decisions that came from a random split are exposures. A user served by an override, or outside the
  rollout, is not part of the experiment.
* The first exposure wins. If a user's variant could change, the later one is ignored; with deterministic
  bucketing it does not change unless someone edits the weights mid-experiment, which is a mistake in itself.
* Metric events before the exposure are not attributed to the variant.

## Versions and the ruleset version

Each flag has its own version, used for `If-Match`. Separately, one counter covers the whole ruleset and
increases on any change to any flag; it is the ETag SDKs poll with. An SDK therefore needs one comparison
to know that nothing changed.

## Why the statistics use only the standard library

So that the service needs nothing beyond FastAPI to run, and so that the numbers a team reads do not
change when a numerical package is upgraded. The price is about a hundred lines (inverse normal, incomplete
gamma) that have to be right, so each is tested against SciPy at a dozen points including the tails.

## What a flag key in the hash would have cost

The hash input uses the salt, not the key, and the salt defaults to the key. If the key were used directly,
renaming a flag would reshuffle every user, and two flags could never be made to move together. With a
separate salt both are possible, and the default is still the safe one.
