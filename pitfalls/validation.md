# Validation: pitfalls

Free for everyone. Read it before you split data, tune a rule or call a result out of sample.

1. **Shuffled cross-validation leaks time.** Neighbouring bars share information, so a random split puts almost the same bar in train and test. Split by time only.
2. **Purge and embargo.** When a label looks ahead (a trade held 10 bars), drop the training rows whose label window overlaps the test window (the purge), and skip a few bars after the test window (the embargo).
3. **Walk-forward is a record of choices, not a free pass.** Fit on a window that ends before each test block, then move forward. If you change the rule after seeing the blocks, the later blocks are no longer out of sample. Log each change as a try.
4. **Tuning inside the test is the usual leak.** Anything chosen using the test block (a threshold, a number of states, a filter) belongs to training. Choose it on earlier data and freeze it.
5. **The hold-out is spent once.** Look at it a single time after the rule is frozen. A second look is a new try and the number of looks goes beside the result.
6. **Count what you tried.** The best of many versions looks better than a typical one. Show the tries logged next to any result, and say the local log is a record on this machine.
7. **Window length matters.** A short test block gives a wide range of outcomes. Show the range, not only the middle.
8. **Regimes and rolls.** A split that puts one market regime entirely in training and another entirely in testing tests the regime, not the rule. Check that blocks span more than one.
9. **After costs.** Validate with the costs you will pay, including spread and borrow where they apply, not gross returns.
10. **Say it plainly.** "In the blocks after the fit date, the rule did X" is a description of what happened. It is not a forecast.

Local tools: use `qwk` walk-forward and purged-split commands when your kit version has them; otherwise write the splits yourself and log each one with `qwk record`.

Credit: split and cross-validation methods from scikit-learn (BSD-3-Clause); the purge and embargo idea is from published work by Marcos Lopez de Prado.
