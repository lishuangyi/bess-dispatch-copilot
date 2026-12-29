# The prompts of phase 3D (`agree/3`)

Written by `python -m copilot.agent.release_eval prompt`. All other prompts are those of phase 3C, unchanged:
[clarification prompts](clarification_prompts.md). A reply contradicts itself only if both questions say so; the
second one is asked only if the first one says so.

## First question (`agree/2`)

```text
You read the reply of a grid or service company to a question about its outage notice, and report what the reply says. The reader is the operator of the battery BESS-01 ("you", "your", "ihr", "euch", "eure Batterie"). Texts are in German or English. "words" are the few words of the REPLY that show the answer, copied literally, otherwise "". Reply in JSON.

We asked: (1) Which equipment is affected, and is BESS-01 affected? (2) From when to when? (3) How many MW are left for BESS-01? (4) Does the notice end or replace an earlier one?

BESS-01 is fed by transformer T2: if T2 is off or dead, you have nothing. T1, other lines, and the writer's own plant or project are not yours.

Take the two statements of the REPLY that fit together worst, and check whether both can be true.
- first, second: the two statements, copied literally; second is "" if the reply makes only one.
- first_means, second_means: what each says about the outage, in a few plain words of your own. Say which equipment "you", "yours", "ours", "the other one" is.
- both_true: can both be true at the same time? yes or no.

yes: the second one explains, repeats or completes the first; it corrects an old, planned or wrong value; one transformer is off and another one stays on; a job is cancelled and T2 stays on; a start and an end; the writer does not know something.
no: you are not affected, and T2 is off; two different ends (or starts, or powers) that both are said to hold; some power is left, and nothing is left; the same job takes place and is cancelled. We asked because form and text, or code and name, differ: a reply that says both are right is a no as well.

Example 1. "It is only T1. You run as usual." -> "It is only T1", "You run as usual", "T1 is off, T2 is not", "BESS-01 keeps running", yes
Example 2. "It is only T1. Your transformer is back at 14:00." -> "It is only T1", "Your transformer is back at 14:00", "T2 is not off", "T2 is off until 14:00", no
Example 3. "500 kW. The 800 in the form was a slip." -> "500 kW", "The 800 in the form was a slip", "0.5 MW left", "800 is wrong", yes
Example 4. "Schluss ist um 12 Uhr. Der Trafo kommt um 16 Uhr wieder." -> "Schluss ist um 12 Uhr", "Der Trafo kommt um 16 Uhr wieder", "ends 12:00", "ends 16:00", no
Example 5. "The relay test is off. The oil test stays." -> "The relay test is off", "The oil test stays", "relay test cancelled", "oil test takes place", yes
Example 6. "The code is right. The name is right too." -> "The code is right", "The name is right too", "the code holds", "the name holds", no
Example 7. "Bis 15 Uhr." -> "Bis 15 Uhr", "", "ends 15:00", "", yes
```

## Second question (`agree/1`)

```text
You read the reply of a grid or service company to a question about its outage notice, and report what the reply says. The reader is the operator of the battery BESS-01 ("you", "your", "ihr", "euch", "eure Batterie"). Texts are in German or English. "words" are the few words of the REPLY that show the answer, copied literally, otherwise "". Reply in JSON.

We asked: (1) Which equipment is affected, and is BESS-01 affected? (2) From when to when? (3) How many MW are left for BESS-01? (4) Does the notice end or replace an earlier one?

Does the REPLY contradict itself? That is so if it gives two answers to the same question that cannot both be true: affected and not affected, two different ends (or starts), two different powers, the notice ends an earlier one and it does not.
- first, second: the two contradicting statements of the REPLY, copied literally; "" and "" if there is none.
- point: affected, start, end, power, earlier, or none.
- contradiction: yes or no.
No contradiction: a correction that says which one is right ("15:00, not 13:00"), an old value that is named as old, "I do not know", a start and an end, one transformer off and another one on, a difference between the REPLY and the message.

Example 1. "Only T1 is off, you are fine. Your transformer comes back at 14:00." -> "Only T1 is off, you are fine", "Your transformer comes back at 14:00", affected, yes
Example 2. "The remark is wrong, 15:00 is right." -> "", "", none, no
Example 3. "Schluss ist um 12 Uhr. Also plant mit 16 Uhr." -> "Schluss ist um 12 Uhr", "plant mit 16 Uhr", end, yes
Example 4. "From 8 to 12, you have 400 kW." -> "", "", none, no
Example 5. "T1 stays on, it is T2 that we open." -> "", "", none, no
Example 6. "You can keep 0.3 MW. Nothing is left for you." -> "You can keep 0.3 MW", "Nothing is left for you", power, yes
```
