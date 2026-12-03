## ADDED Requirements

### Requirement: Open owner questions named to the product team
An *open owner question* of a team SHALL be a handover sent by that team to the owner team that is open and whose owner part is not finished (as defined in *Waiting for a handover's result*), whatever created it. The idle-ask and goal-check prompts SHALL list the product team's open owner questions, each with its ID, title, local creation time and that it is still unanswered, and SHALL state: do not open a new handover to the owner about something already asked there; with genuinely new information about it, add a comment to the open one (`ho comment`). The idle-ask prompt SHALL also ask to give, for each item in `waiting_for_owner` that is already asked in an open owner question, that handover's ID as `asked_in`; the idle verdict SHALL accept `asked_in` as an optional field of such an item. When there is no open owner question the block SHALL be left out; when the team's handovers cannot be read it SHALL be left out and the failed call shown as a problem. `dry-run` SHALL list the open owner questions the next idle ask would name.

#### Scenario: Open escalation named in the idle prompt
- **WHEN** `product` has an open, unanswered handover to `owner` titled `RB-7: choose the store price` and no candidate remains
- **THEN** the idle prompt names its ID, title and creation time as still unanswered and says not to open a new owner handover about it but to comment on it

#### Scenario: Named in the goal check
- **WHEN** a goal check starts while that handover is open
- **THEN** the goal-check prompt names it with the same rule

#### Scenario: Answered question not named
- **WHEN** the owner has responded to it
- **THEN** neither prompt names it

### Requirement: Same owner-waiting item
The dispatcher SHALL decide whether an owner-waiting item or a new owner handover is about the same item as an open owner question by their *item keys*, without needing a hub field. Keys are backlog IDs (a token of letters and digits, a hyphen and digits, such as `RB-7`, compared without case, that is not a handover ID) and handover IDs. The keys of an open owner question SHALL be its own ID, the backlog and handover IDs in its title, its references, its tags that are backlog IDs, and for a dispatcher idle escalation the backlog IDs of each listed item. The keys of an owner-waiting item of an idle verdict SHALL be the backlog and handover IDs in its text and its `asked_in`. The keys of a new owner handover SHALL be the backlog and handover IDs in its title, its references, its tags that are backlog IDs and the handover IDs in its body. Two are about the same item when their keys intersect; when one of them has no key, when their texts are equal after case folding and collapsing everything but letters and digits to single spaces (an item's text against the question's title and listed items; a handover's title against the question's title). When several open questions match, the oldest one covers the item. The rule SHALL be documented with neutral examples.

#### Scenario: Backlog ID in the title
- **WHEN** `product`'s open owner question is titled `RB-7: choose the store price` and an idle verdict lists the item `RB-7 publication`
- **THEN** the item is covered by that question

#### Scenario: Asked-in given
- **WHEN** an idle verdict lists an item `the publication task` with `asked_in` naming an open owner question of `product`
- **THEN** the item is covered by that question

#### Scenario: Different item
- **WHEN** `product`'s only open owner question is about `RB-7` and an idle verdict lists `RB-9` waiting for the owner
- **THEN** `RB-9` is not covered and is escalated

### Requirement: Duplicate owner question from an idle ask or goal check
After an idle-ask or goal-check session of the product team, the dispatcher SHALL look for handovers to the owner that the session created (in the team's sent handovers after the session and not before it). Each one that is about the same item as an open owner question the team had before the session (*Same owner-waiting item*) SHALL be folded into the oldest such question: the dispatcher SHALL comment on the open question, in the team's name, with the duplicate's ID, title and body, and only then close the duplicate in the team's name with a message naming the open question; it SHALL print one console line naming both and write an `owner_duplicate_folded` run-log event. If the comment fails the duplicate SHALL be kept, with a problem line and an `owner_duplicate_kept` event; if the close fails after the comment, the same. New owner handovers about other items, owner handovers created by work sessions, and those of other teams SHALL be left unchanged.

#### Scenario: Session repeats an open question
- **WHEN** `product` has an open owner question `HO-A` about `RB-7`, and its idle-ask session creates an owner handover titled `RB-7: still waiting for the price` whose body says it was already asked in `HO-A`
- **THEN** `HO-A` gets a comment with the new handover's title and body, the new handover is closed with a message naming `HO-A`, the console shows one line naming both, and `owner_duplicate_folded` is written

#### Scenario: Session asks about another item
- **WHEN** during the same state the goal-check session creates an owner handover about `RB-9`
- **THEN** it stays open and unchanged

#### Scenario: Comment fails
- **WHEN** the comment on `HO-A` fails
- **THEN** the duplicate stays open, a problem line is shown and `owner_duplicate_kept` is written

#### Scenario: After the owner answered
- **WHEN** the owner has responded to `HO-A` and a later idle-ask session creates an owner handover about `RB-7`
- **THEN** it is not folded

## MODIFIED Requirements

### Requirement: Asking for the next task when idle
When no candidate remains, and the option is enabled in the configuration, the dispatcher SHALL run one session in the product team asking it to choose the next work by its usual task-choice rule from its backlog, its technical debt and its own regular product tasks together. A regular task that is overdue or due within a day SHALL go first, in place of a usual task, and the product team SHALL do it itself in that session; the prompt SHALL point to the task-choice rule and schedule named in the team's own instructions without naming team files; otherwise it hands over the best backlog task that a technical team can do fully without a human (preferred) or partly, or answers that none should be started. The prompt SHALL ask for exactly one backlog item per handover, bundling items only when they are strongly linked or there is a strong reason to do them together, with that reason stated in the handover. When items are escalated or stalled, the prompt SHALL name each of them (handover, team, reason) and SHALL ask for ready work that does not depend on them, stating that a blocked item is no reason to leave other ready work waiting and that `none` is right only when every ready item waits for the owner or depends on a blocked item. The session SHALL return a structured verdict: `handed_over`, `did_regular` or `none`, a reason, and the backlog items that wait for an owner decision. After `did_regular` the dispatcher SHALL treat the idle ask as due again at once, unless the last three idle asks all returned `did_regular`; then it waits as after `none` and writes `idle_regular_limit` to the run log. When the verdict is `none` and items wait for the owner, the dispatcher SHALL escalate only the items that no open owner question of the product team already covers (as defined in *Same owner-waiting item*): it SHALL send one escalation handover to the owner listing those items and naming, for every other item, the open question it is already asked in. When every item is covered, it SHALL send nothing, write `idle_escalation_skipped` with the covering handovers to the run log, and show `waiting: <handover ID> closed` for each of them (the condition text of *Wait conditions*) in the verdict's console line; a later re-ask by time SHALL NOT escalate a covered item again. When the product team's handovers cannot be read, it SHALL send nothing if its last idle escalation listed the same items, and write `idle_escalation_skipped`. After an idle ask that returned `handed_over` or `none` the dispatcher MUST NOT ask again until the hub shows new activity or, when `idle_reask_minutes` is greater than zero, until that many minutes of awake time have passed since the end of the last session; with `idle_reask_minutes` set to 0 it asks again only on new hub activity. The console line of a `none` verdict SHALL give its reason and, when a re-ask is due by time, its local time.

#### Scenario: Backlog asked once
- **WHEN** the hub has had no candidates and no new activity since the last idle question, and fewer than `idle_reask_minutes` of awake time have passed
- **THEN** the dispatcher does not start another idle session

#### Scenario: Asked again after a quiet hour
- **WHEN** `idle_reask_minutes` is 60, an idle ask returned `none` at 09:26 and the hub has shown no new activity since
- **THEN** the dispatcher starts the next idle session at 10:26, and the console line of the 09:26 verdict named 10:26

#### Scenario: Re-ask by time switched off
- **WHEN** `idle_reask_minutes` is 0 and an idle ask returned `none`
- **THEN** no further idle session starts until the hub shows new activity

#### Scenario: Sleep does not count toward the re-ask
- **WHEN** `idle_reask_minutes` is 60, an idle ask returned `none` at 09:26 and the computer slept from 09:40 to 11:00
- **THEN** the next idle session starts at 11:46, not on wake

#### Scenario: Overdue regular task goes first
- **WHEN** no candidate remains, the product team's weekly report was due two days ago and a high-priority backlog item is ready
- **THEN** the idle prompt asks the team to choose from backlog, technical debt and regular tasks with overdue regular tasks first; the team writes the weekly report itself and returns `did_regular`, and the dispatcher runs the next idle ask right after it

#### Scenario: Regular task does not wait for hub activity
- **WHEN** an idle ask returned `did_regular` and the session changed only the product team's repository
- **THEN** the next idle ask starts in the next loop, without waiting for hub activity or `idle_reask_minutes`

#### Scenario: Regular tasks limited to three in a row
- **WHEN** three idle asks in a row returned `did_regular` and the hub has shown no new activity
- **THEN** the dispatcher writes `idle_regular_limit` to the run log and waits for hub activity or `idle_reask_minutes` of awake time before the next idle ask

#### Scenario: One item per handover
- **WHEN** the product team is asked for the next task
- **THEN** the prompt asks for one backlog item, and for a stated reason if it bundles several

#### Scenario: Blocked item named, other work asked for
- **WHEN** `HO-1` of `app` is escalated to the owner and no candidate remains
- **THEN** the idle prompt names `HO-1`, its team and reason, and asks for ready work that does not depend on it

#### Scenario: Nothing left without the owner
- **WHEN** the idle session returns `none` with two backlog items waiting for an owner decision
- **THEN** the owner receives one escalation handover from the product team naming both items and the reason

#### Scenario: Same owner items on a re-ask
- **WHEN** a re-asked idle session returns `none` with the same two backlog items waiting for the owner as the last idle escalation, which is still open and unanswered
- **THEN** no new escalation handover is sent, `idle_escalation_skipped` and the verdict are written to the run log, and the console line shows `waiting: <that escalation's ID> closed`

#### Scenario: Different owner items on a re-ask
- **WHEN** a re-asked idle session returns `none` with a third backlog item waiting for the owner besides the two of the last idle escalation, which is still open
- **THEN** one new escalation handover naming only the third item is sent, and its body names the open escalation for the other two

#### Scenario: Re-ask by time does not re-escalate
- **WHEN** `product`'s escalation about `RB-7` is open and unanswered, and idle asks at hub activity and an hour later by time both return `none` with `RB-7` waiting for the owner
- **THEN** no second owner handover about `RB-7` is open after either ask

#### Scenario: Escalated again after the owner answered
- **WHEN** the owner responded to `product`'s escalation about `RB-7` and a later idle ask returns `none` with `RB-7` still waiting for the owner
- **THEN** a new escalation about `RB-7` is sent

#### Scenario: Hub not readable
- **WHEN** `ho list --from product` fails during an idle escalation and the verdict names the same items as the last idle escalation
- **THEN** no escalation is sent and `idle_escalation_skipped` is written

#### Scenario: Nothing to do at all
- **WHEN** the idle session returns `none` with no items waiting for the owner
- **THEN** no escalation handover is sent and the verdict is written to the run log
