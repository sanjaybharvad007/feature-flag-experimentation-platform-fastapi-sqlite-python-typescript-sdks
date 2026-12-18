# Running an experiment with this service

The numbers quoted here are from the experiments in the README.

## Before

1. **Decide the metric and the smallest effect worth acting on.** Ask the calculator:
   `GET /v1/experiments/sample-size?base_rate=0.10&relative_lift=0.10` says 14,751 users per variant. Halving
   the detectable lift roughly quadruples that.
2. **Decide when you will look.** Once, when the planned sample is reached. Looking ten times on the way
   and stopping at the first significant result turns a 5% false positive rate into 19%.
3. **Create the flag disabled, with both variants and `default_rollout` at the share of users you want in
   the experiment.** Test with an override for your own user id; overrides are not counted as exposures.

## During

4. **Enable it and check the sample ratio first.** `srm.mismatch` should be false. With a 50/50 flag, a
   51/49 split is caught almost always once 100,000 users are in, and rarely at 10,000, so check again later.
   If it is true, stop: assignment or logging is broken and the comparison means nothing.
5. **If something breaks, use the kill switch.** Server-side evaluation changes on the next request; SDKs
   change within one polling interval.
6. **Do not change the weights or the salt while it runs.** Raising the rollout is safe: users already in
   stay in and keep their variant.

## After

7. **Read the interval, not only the p-value.** In the README's planted experiment the true difference was
   2.0 points and the estimate was 2.9, with an interval of 1.5 to 4.3. The point estimate of a single
   experiment that reached significance tends to be too large.
8. **Ship by raising the winning variant's weight or the rollout to 100, then remove the flag from the code
   and archive it.** A flag left in place is a branch nobody tests.

## What this service will not tell you

Whether the effect lasts, whether it differs between groups of users, whether two experiments interfere,
or whether a metric counted per page view is significant (it assumes one observation per user).
