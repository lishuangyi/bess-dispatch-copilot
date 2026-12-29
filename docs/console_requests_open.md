# Console, step 1: the five open requests

Written 2026-12-29 for step 1 of the [operating console](console_stage.md).

**Who wrote them.** The definition says the owner writes them. On 2026-12-29 the owner decided that Codex (GPT-6.3 Astra, xhigh) writes them instead. It worked in a fresh session with the situation of the operator only: battery, markets, gate times, 08:30. It was not given the scope, the page list or the project, was told to read no files, and was told that the limits of the assistant were withheld on purpose. The text below is unchanged; only the headings say "Request".

**What follows from that.** The requests show what a model thinks an operator would ask. They do not show that the owner has such requests, nor how often; the frequencies are the model's estimates.

## The requests, as written

### Request 1

**对话**

“下周三厂家要来做保养，得把站停两个钟头，你帮我看看几点停损失最小？”

“他们上午八点到十二点、下午一点到五点都能来，得一口气干完。”

“要是上午也就比下午少挣个五十欧以内，我就约上午了，省得他们干不完拖到晚上。”

**我的意思是**

下周三在 08:00–12:00 和 13:00–17:00 两个范围内，分别找出连续停站两小时、全天预计净收益损失最小的安排。停站期间不能充放电，也不能提供调频。
以正常运行的收益为准，上午最佳方案比下午最佳方案多损失不超过 50 欧元就选上午。

**多久一次**

估计每年 2～4 次。

### Request 2

**对话**

“电网那边刚来通知，明天中午只让咱们往外送一半，早上报出去的 FCR 还保得住吗？”

“就十一点到下午两点，往里充还是照旧。他们说调频的时候也不能超过五百千瓦。”

“要是有哪段实在保不住，你跟我说清楚几点到几点、差多少，我得赶紧给交易那边打电话。”

**我的意思是**

明天 11:00–14:00 并网点净送出功率不得超过 500 千瓦，充电上限仍为 1 兆瓦。早上已报的 FCR 按中标量算，结果尚未出来的按全部中标算。
允许调整尚未定下来的充放电安排，检查能否始终留足双向调频能力。做不到就列出各时段最少还缺多少千瓦。

**多久一次**

估计每年 0～3 次，跟当地电网的检修和线路情况有很大关系。

### Request 3

**对话**

“我刚看了一眼，电池怎么才剩两成，今天十点以前还能充回一半吗？”

“十点开始往外卖的那几笔电可别动啊。”

“你帮我比一下，现在能买就买，跟等到九点以后再充，钱上能差多少？”

**我的意思是**

今天 08:30 实际电量为 20%，要求 10:00 达到 50%，保留已经成交的电量和调频承诺，包括 10:00 起的售电安排。
通过日内市场补电，可以分几次充。比较从现在最早还能买到的交割时段开始充，以及只用 09:00 以后交割的电来充，两种情况下最低要花多少钱。达不到目标就说明还差多少电。

**多久一次**

估计每月 2～5 次，调频调用比较集中的时候会多些。

### Request 4

**对话**

“老板看了上个月的数，觉得咱们这电池跑得有点狠，想知道一天最多跑一圈得少挣多少钱。”

“就拿刚过去这三十天算吧，调频放出去的电也得算进去，厂家那边是一起记的。”

“那要是三十天一共给三十圈，哪天行情好就多跑点，哪天不好就歇着，跟每天卡死一圈差多少？”

**我的意思是**

用最近 30 个完整自然日的行情和调频调用情况回算，电池侧累计放出 2 兆瓦时算一圈，零散放电也累加。
比较原来的运行规则、每天最多一圈且不能结转、30 天合计最多 30 圈三种情况下的净收益。三种方案的期初和期末电量分别保持一致。

**多久一次**

估计每年 2～4 次，通常在跟业主盘点收益和电池使用情况的时候。

### Request 5

**对话**

“明天中午那段 FCR 没中，我看电价又要跌到负的了，九点这轮还值不值得报往下调？”

“我就怕到时候得给调频留着地方，电最便宜的时候咱们自己反倒充不进去。”

“就说中午十二点到下午四点这一档吧，整个兆瓦都报出去的话，光是让咱们留着这四个小时，得给多少钱才划算？”

**我的意思是**

比较明天 12:00–16:00 整段提供 1 兆瓦负向 aFRR 和整段不报负向 aFRR 两种安排。其余时段和市场的买卖可以相应调整，全天起始和结束电量保持一致。
计入预计的调频调用、调用结算和电能买卖收益，算出两种安排全天预计净收益打平时，这四小时合计需要拿到多少欧元的容量费。

**多久一次**

估计每月 1～3 次，春夏阳光好的时候更常碰到。

## Judgement of the reviewer (2026-12-29)

Codex (GPT-6.3 Astra, xhigh) in a second fresh session, with the [definition](console_stage.md), the [page list](console_page.md), the requests above and read access to the code. It was not told what Claude expected.

**In scope: 0 of 5. Covered by the page: 0 of 5. Undecided: 0.** The condition of step 1 (at least 3 of 5 in scope) is not met.

| Request | Why it is out of scope | What the code already has |
| :--- | :--- | :--- |
| 1, two hours of maintenance | next Wednesday, not tomorrow; asks for a difference in net earnings, not in planning value | the window search itself is K3; a forecast for later days and net earnings are missing |
| 2, half the export, does the FCR share hold | K2 has one power per period, not separate ones for export and import; the smallest shortfall per slot is not calculated | most of the solving: `SlotCaps` already writes one row per direction, with the same limit in both |
| 3, recharge this morning | today, a stored energy at a certain time, intraday purchases | energy limits per slot in `src/copilot/solver.py`; no intraday purchase in the calculation |
| 4, one cycle a day over the last 30 days | the past, cycles that include activation, a budget over several days | one cycle within one day (K4) |
| 5, what must a negative aFRR block pay | a single block and direction cannot be fixed; activation and settlement are missing | offers can be fixed; expected payment and day-ahead revenue |

**Other readings.** If request 1 meant tomorrow and planning value, it would be in scope and covered by the page in 3 operations (P3, P5, P6). The meaning given says otherwise. Even with that reading, the count would be 1 of 5.

**A change of scope that would reach 3 of 5:** "seen from 08:30 now, can one chosen future day keep its FCR share, and what does it earn net" (requests 1, 2 and 5). It needs forecasts for later days, separate limits per direction, a calculation of the shortfall, a model of activation and net earnings, more page operations, and C1 to C4 again. Main risk: looking ahead, by using a forecast or commitment that does not exist yet at 08:30.

**The reviewer recommends stopping at step 1.** The mismatch shows that the scope does not fit what a model imagines an operator needs. It does not prove that the owner has no such need, and it is a weak reason for that much work.
