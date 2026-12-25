# How this can be fooled

Our checks catch some mistakes and miss others. Here is how a result can still be wrong.

- **A count you skipped.** The local log is a record on this machine. An agent or a person can skip the hook or the library, and a run that was never logged is not counted. Only the server's count is a count we hold.
- **No record link = not ours.** A card or chart with no link back to a record we hold did not come from our records: treat it as the sender's own claim. A record link shows what we recorded and when. It does not show that the result will hold up. Anyone can edit an image or a page.
- **Data you brought.** A converter that mislabels timestamps, or a file edited after it was checked, can give a clean-looking result. The data checks look at the file, not at the world.
- **A leak the tests do not reach.** The truncation test catches a signal that reads the future by bar. It does not catch a leak through a feature built on the whole sample, such as a scaling or fit done before the split.
- **Tries you did not tell us.** Work done in another tool, another folder or by hand is invisible to the count. A count of one on an idea you tried a hundred times elsewhere is wrong.
- **Hold-out reuse.** Spending the hold-out and then changing the rule leaves a hold-out that has been looked at. The record shows the spend; it cannot stop you from choosing again.
- **A band is a description.** A band drawn from your own backtest says what your past looked like, not what the next stretch will do.
- **Costs and fills.** If the costs you typed are lower than the ones you pay, the result is better than yours will be.
- **Small samples.** A result from few trades can be luck in either direction. Look at the range shown.

None of this is a reason to ignore a result. It is the list of things to check before you lean on one.
