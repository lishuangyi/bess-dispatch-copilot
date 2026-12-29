# The rival page: operations, calculations and limits

Written 2026-12-26 as step 0 of the [operating console](console_stage.md), **before Claude has seen any request of the owner.** A specification only: no code of the page or the console exists.

**Rule for changes.** After the first request has been seen, this list changes only by a dated note. The page may gain operations; it may not lose any. A calculation added for the console is added to the page as well.

## Calculations, the same for page and console

All of them for one delivery day, with what is known at 08:30 on the day before, under the strategy that the rules recommend.

| | Calculation | Input | Result |
| :--- | :--- | :--- | :--- |
| K1 | The day without a request | - | plan, offers, stored energy, forecast prices, FCR share, known limits, strategy |
| K2 | The day with fixed limits | up to 6 periods, each with the power left (0 to 1 MW) | loss of planning value against K1; change of expected aFRR payment, of planned day-ahead revenue and of the energy at midnight; plan |
| K3 | Search for periods | power left; 1 to 3 parts with their lengths; allowed and excluded times; shortest distance between parts; start grid | K2 for every possible placement, sorted by loss |
| K4 | Another way to run the day | normal, at most one cycle, or SoC 10-90 % | as K2; also combined with K2 and K3 |

A placement or a day without a schedule is reported as impossible, with the reason if code can name it (an FCR share that does not fit, a stored energy that cannot be reached). A timeout or an error is reported as such.

## Limits, the same for both

| Limit | Value | Reason |
| :--- | :--- | :--- |
| Start grid | 60 minutes, or 15 minutes. On days that the market traded in hours only 60 | planner's slots |
| Shortest part | one step of the grid | the planner limits every slot that a period touches |
| Distance between parts | 0 or more; parts never overlap | |
| Placements in one search | at most 400 | about 30 s at 0.075 s each |
| If a search is larger | it does not start; the message names the size and says that times or grid have to be narrowed | no silent coarser search |
| Days with 23 or 25 hours | clock times are local, lengths are real hours | |
| Equal | losses that differ by less than 0.5 EUR | [definition](console_stage.md) |

For orientation: one part of 2 hours on the hourly grid has 23 placements, on the 15-minute grid 89. Two parts of 1 hour have 276 on the hourly grid; on the 15-minute grid the times have to be narrowed first.

## What the page can do

| | Operation |
| :--- | :--- |
| P1 | Show the day without a request: forecast price, planned power, stored energy, reserve offers, FCR share and known limits, per slot |
| P2 | Enter up to 6 fixed periods with the power left, change or delete them |
| P3 | Enter a search: power left, 1 to 3 parts with a length each, up to 4 allowed and 4 excluded periods, shortest distance, grid |
| P4 | Choose normal, one cycle or SoC 10-90 % |
| P5 | See all placements in a table with loss and the three changes, sort by any column |
| P6 | Filter the table: loss at most X, or at most X above the best; start after or end before a time |
| P7 | See for every start hour the loss as a bar chart (one part) or as a grid (two parts) |
| P8 | **Series:** let one field take up to 8 values at once (for example length 1, 2, 3, 4 hours, or power 0, 0.25, 0.5 MW) and see the best placement and its loss for each. The limit of 400 placements holds for each value |
| P9 | Save a variant under a name, up to 8, and load it again with all its fields |
| P10 | Compare saved variants side by side, with the differences between any two |
| P11 | Show plan and stored energy of any placement next to the day without a request |
| P12 | Keep all other fields when one is changed |

**Not on the page, and not in the console:** another day than tomorrow, a stored energy until a certain time, anything after the award, other strategies, reasons for past decisions, applying anything.

## When the page covers a request

As in the [definition](console_stage.md#the-rival): a sequence of P1 to P12 gives the complete answer without arithmetic by hand, without copying results from one calculation into the next, and without trying out many settings by hand.

- **"Many"** is more than 3 runs in which the same field is changed only to find a value that meets a condition. Variants that the person named themselves do not count.
- **Copying a result** means that a number from one result has to be typed into a field for the next calculation. Loading a saved variant is not copying.
- Reading off the smallest, the first or the last row of a table is not arithmetic. Subtracting is, unless P10 shows the difference.
- The number of operations is written down for every request.

## Defaults that need no question

The console may assume these, if it shows them with the answer. Everything else that matters has to be asked. The page has the same values preset.

| Said | Assumed |
| :--- | :--- |
| nothing about the day | the next delivery day, 00:00 to 24:00 |
| "off", "without power", "maintenance" without a power | 0 MW |
| "half power" | 0.5 MW |
| a length without parts | one part |
| nothing about the grid | 60 minutes |
| nothing about the way to run the day | normal |
| "noon", "lunch" | 12:00 to 13:00 |
| "morning", "afternoon", "evening", "night" | 06:00 to 12:00, 12:00 to 18:00, 18:00 to 22:00, 22:00 to 06:00 (within the delivery day: 00:00 to 06:00 and 22:00 to 24:00) |
| "cheapest", "best" | least loss of planning value |
