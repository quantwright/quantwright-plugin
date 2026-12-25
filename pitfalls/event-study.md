# Event studies: pitfalls

1. **Use the time the event became public**, not the time it refers to. Earnings, macro releases and filings have release times; a daily bar may hold both before and after.
2. **Estimation window ends before the event.** Fit the normal return on data that stops before the window you measure.
3. **Overlapping windows** make events dependent. Say how many events overlap and use an error that allows for it.
4. **Clusters in calendar time** (many events on the same day) are one draw, not many.
5. **Window length is a try.** Each pre and post window you tried counts.
6. **Cost and timing of the trade**: you cannot trade the open if the news came during the session.

Credit: methods from statsmodels (BSD-3-Clause).
