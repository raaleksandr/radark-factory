## MODIFIED Requirements

### Requirement: Waiting for a handover's result
An item SHALL be held, not selected as work, while its team has an open handover that references it and has a recipient whose part is not finished. An item SHALL also be held while its work is delegated: an event of the item's team on the item other than `seen` (its acknowledgement, a comment) names, by full handover ID, a handover that the same team created, that is open, that is not the item itself and not an escalation handover, and that has a recipient whose part is not finished. A named ID that is unknown, closed, finished, an escalation handover or created by another team MUST NOT hold the item. A part is finished as `ho` defines it per `expects`: `ack` acknowledged or declined, `done` done or declined, `response` answered or declined; `pending` and `returned` are never finished. Escalation handovers do not hold an item. The hold ends when every such handover is finished or closed. A return of the held item by its own sender SHALL release it for one session only: once a session of the item's team for that item has started after the latest return, the item is held again until the hold ends or the sender returns it again. When a hub call needed to decide a hold fails, the hold stored for the item SHALL be kept for that check: a failing call neither releases nor creates a hold.

#### Scenario: Waiting for a configured team
- **WHEN** `app` has sent HO-20261025-mn12, referencing its item HO-20261025-pq34, to the configured team `backend`, and `backend`'s part is pending
- **THEN** HO-20261025-pq34 is not selected, and `backend`'s HO-20261025-mn12 is selected although HO-20261025-pq34 has newer hub activity

#### Scenario: Result arrives
- **WHEN** `backend` marks HO-20261025-mn12 done
- **THEN** the sender's review of HO-20261025-mn12 is selected as before, and HO-20261025-pq34 is selectable again

#### Scenario: Part returned to the recipient
- **WHEN** `app` returns its handover's part to `backend`
- **THEN** the referenced item is held again until `backend` finishes the part

#### Scenario: Acknowledgement is enough
- **WHEN** the waiting handover expects `ack` and the recipient has acknowledged it
- **THEN** the referenced item is not held

#### Scenario: Request to the owner
- **WHEN** a team has sent the owner a direct request (not an escalation handover) that references its item and the owner has not answered it
- **THEN** the item is held until the owner answers or the request is closed

#### Scenario: Item returned while it waits
- **WHEN** `product` returns HO-20261031-de34 to `app` while `app`'s HO-20261031-bc12 to `backend`, referencing it, is still pending
- **THEN** one apply session of `app` for HO-20261031-de34 is selected; after it ends without `ho done`, HO-20261031-de34 is held again and `backend`'s HO-20261031-bc12 is selected next

#### Scenario: Returned again
- **WHEN** a held item had its one session after a return and its sender returns it once more
- **THEN** one more session is selected for it

#### Scenario: Item returned or cut short
- **WHEN** a held item was returned to its team by its own sender and no session for it has started since, or its last session was cut by a time limit or an interruption and is to be resumed
- **THEN** the item is selected as before

#### Scenario: No stall while waiting
- **WHEN** an item is held for several loop iterations
- **THEN** no session runs for it and its count of sessions without progress does not change

#### Scenario: Delegated work named in the acknowledgement
- **WHEN** `product` acknowledged HO-20261201-ab12 with a body naming HO-20261201-cd34, which `product` created without a reference to HO-20261201-ab12, and `app`'s part of HO-20261201-cd34 is pending
- **THEN** HO-20261201-ab12 is not selected for `product`, its count of sessions without progress does not change, and it is neither stalled nor escalated for that wait

#### Scenario: Delegated work finished
- **WHEN** `app` marks HO-20261201-cd34 done, or HO-20261201-cd34 is closed, while HO-20261201-ab12 is still open
- **THEN** HO-20261201-ab12 is selectable again as before

#### Scenario: Named ID that does not hold
- **WHEN** `product`'s acknowledgement of HO-20261201-ab12 names a handover that is closed, an ID the hub does not know, or a handover created by `app`
- **THEN** HO-20261201-ab12 is not held and is selected as before

#### Scenario: Acknowledged without delegation
- **WHEN** `product` acknowledged HO-20261201-ab12 and no open handover of `product` references it or is named in its events
- **THEN** HO-20261201-ab12 is selected as before, and sessions without progress count towards stalling it as before

### Requirement: Reporting a held item
When an item starts being held the dispatcher SHALL print one console line naming the item, its team and each handover it waits for with the recipient and its state, and write a `waiting_for_handover` run-log event; a wait found through a delegation named in the item's events (not through a reference) SHALL be marked `delegated` in that line, in the run-log event, in `dry-run` and in `status`, as `<handover> (delegated, <recipient>, <state>)`. When the hold ends it SHALL print one line and write `wait_ended`. `dry-run` SHALL list every held item with the handovers it waits for.

#### Scenario: Hold starts and ends
- **WHEN** HO-20261025-pq34 starts waiting for HO-20261025-mn12 and later `backend` finishes it
- **THEN** the console shows one line saying HO-20261025-pq34 waits for HO-20261025-mn12 (`backend`, pending), and later one line saying it is selectable again; further loop iterations print nothing more about it

#### Scenario: Dry run
- **WHEN** the owner runs `dry-run` while HO-20261025-pq34 is held
- **THEN** the output names HO-20261025-pq34, HO-20261025-mn12, `backend` and the part's state, and HO-20261025-pq34 is not offered as the next step

#### Scenario: Delegated wait
- **WHEN** HO-20261201-ab12 of `product` starts being held because its acknowledgement names HO-20261201-cd34, whose `app` part is pending
- **THEN** the console shows one line saying HO-20261201-ab12 (`product`) waits for HO-20261201-cd34 (delegated, `app`, pending) and is not selected until it is finished, and `dry-run` shows the same wait

## ADDED Requirements

### Requirement: Linking delegated work in work prompts
The apply prompts (new and returned) and the act prompt of every workflow profile SHALL carry one dispatcher-owned sentence: when the team hands work of this handover to another team with `ho new`, it passes `--ref <this handover's ID>` and names the new handover's ID in its acknowledgement or comment on this handover, so the handover is held until that work is finished. Propose, review and archive prompts SHALL NOT carry it. Profile template files are not changed by this sentence.

#### Scenario: Act prompt asks for the reference
- **WHEN** the dispatcher renders the act prompt for `product` on HO-20261201-ab12
- **THEN** the prompt tells the team to pass `--ref HO-20261201-ab12` to `ho new` when it delegates the work and to name the new handover's ID on HO-20261201-ab12

#### Scenario: Not in review
- **WHEN** the dispatcher renders a review or archive prompt
- **THEN** the prompt does not carry the delegation sentence
