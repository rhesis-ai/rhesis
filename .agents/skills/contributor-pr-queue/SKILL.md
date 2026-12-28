---
name: contributor-pr-queue
description: Screen, prioritise and follow up on all open pull requests from outside contributors, and the issues where they're waiting for us. Shows whose turn it is, what CI and peqy say, what overlaps, what to do first, and drafts the replies and nudges. Use for "where do we stand with external PRs", "any news from contributors", triage, nudging, or planning the merge order. To review one PR in depth, use contributor-pr-review.
---

# Manage the contributor queue

The aim is that nobody waits without knowing why, and that our review time goes where it matters
most. The result is a ranked list with one next step per PR, and drafts for the replies.

Screening is read-only. **Approving CI, posting, labelling, assigning, pushing, closing and merging
each need the maintainer's OK.** Ask once for a batch, listing the PRs and the exact action.

## 1. Collect

```bash
python3 .agents/skills/contributor-pr-queue/open_prs.py
```

It lists each fork PR with whose turn it is, CI, sign-off, peqy's state on the current commit, flags
and overlaps, then the issues where someone outside the team wrote last. `--json` adds the paths and
the IDs of the CI runs to approve.

Don't answer from memory or from an earlier list. State changes within hours, and the script's facts
have limits too:

- "Turn" goes by the last commit or comment. Read the thread before you rely on it: a "thanks!" from
  a contributor needs no answer, and a push may not cover everything we asked for.
- "Outside the team" comes from GitHub's membership, which hides private members.
- `green` means green when it ran. `main` may have moved since.
- `conflicts unknown` means GitHub is still working it out. Run the script again.

Then read each PR's title, description and changed paths, plus the thread if there is one. That's
enough to rank it. Save the diff for the review.

## 2. Unblock CI first

CI for forks doesn't run until we approve it, on every push. Until then a PR has no test result, and
`green` peqy and DCO checks can make it look tested. Approving costs a minute and saves the
contributor a day.

For each PR that needs approval, read the diff for anything that shouldn't run: see "Is it safe to
run?" in `contributor-pr-review`. PRs flagged `READ BEFORE RUNNING` or `dependencies` need the closest
look. Give the maintainer the list of safe ones, and after the OK:

```bash
gh api -X POST repos/rhesis-ai/rhesis/actions/runs/<run id>/approve
```

## 3. Look across the PRs

Some things only show up when the PRs are side by side:

- **The same idea in several PRs.** Would one shared fix replace them? Decide that before reviewing
  any of them.
- **Stacks.** A PR that builds on another waits for it. Review and merge from the bottom.
- **Shared files and migrations.** Pick the order, and tell whoever goes second to expect a rebase.
  Set a migration's `down_revision` right before the merge, not days earlier.
- **Two people on one problem**, or a PR for an issue that's assigned to someone else. The person who
  asked first goes first, unless they've stepped back.
- **Work we have under way.** Check our own open PRs and branches for the same area.
- **One contributor with many open PRs.** Suggest an order, and finish some before starting more. Be
  careful that others don't wait behind them.

## 4. Rank

Go down this list. Within a group, whoever has waited longest comes first, and a first contribution
goes ahead of the rest.

1. **Urgent**: security, data loss, an outage, or a deadline outside our control. Handle security with
   the maintainer in private.
2. **Nearly done**: approved or one small point from merging. Finish these before opening new reviews.
3. **Users get wrong results today**: wrong numbers, lost data, a broken main path. Shown, not
   assumed.
4. **Direction needed**: large or architectural, or no agreed design. The full review can wait, but
   the first reply can't. Every day of silence is a day of work that may be thrown away.
5. **Small proven fixes**: quick to check. Take them in batches by area.
6. **Agreed features** with an issue behind them.
7. **Hardening without a shown problem**: ask for the case that triggers it.

Move a PR up if others build on it or if we promised the contributor something. Size alone is no
reason to put one off: split the review or ask for a split. `CONTRIBUTING.md` links here, so
contributors read this list too.

Give each PR one next step: approve CI, review, reply on direction, answer a question, nudge, finish
it ourselves, merge, or close. Name who takes it. Visible changes to the UI go to the frontend code
owner in `.github/CODEOWNERS`.

## 5. Keep in touch

Use `../contributor-pr-review/replying.md` for every message. `CONTRIBUTING.md` says we aim to reply
within two days. Hold to that, even if all we can say is what happens next.

| Situation | What we do |
|---|---|
| No reply from us for a day | Reply. If the review has to wait, thank them and say what happens next |
| They've answered our review | Check each earlier point against the new commit, then reply |
| They're quiet for about five days | Friendly nudge with exactly what's left |
| Still quiet a week later | Offer to finish it or close it for now. Mention holidays if there are any |
| Small leftovers, no answer | Finish it ourselves, keep their commits and credit, and tell them |
| Blocked by us, such as a design decision | Say so, say what they can leave alone, and don't nudge |
| We asked for something our rules no longer want | Tell them, and take the extra work on ourselves |

**Issues:** when someone offers to work on one, answer quickly. If it's free, assign them, point to
the code to start from, and mention the sign-off. For anything that deletes data, touches the
database or changes the design, ask for a short plan first. If two people offer, the first one gets
it, and we suggest another issue to the second. Give an offer an end date if someone else is waiting.

**peqy** reviews before us. Its approval means "ready for our review", not "ready to merge". If its
review is on an older commit, or missing, check why before waiting for it. If it asks for something
that goes against our rules, tell the contributor to ignore it.

## 6. Report

Start with what needs the maintainer, then the rest:

```markdown
**Needs you:** decisions and approvals, as a short numbered list
**CI to approve:** #… (diffs read, nothing unusual) · held back: #… (why)

| Order | PR | Who | Why here | Next step |
|---|---|---|---|---|

**Together:** duplicates, stacks and merge order
**Waiting on others:** PR, on whom, since when, when to nudge
**Issues to answer:** issue, what they ask, suggested answer
**Drafts:** the messages, ready to post
```

Then review the PRs one at a time with `contributor-pr-review`, from the top. After each round, look
at what we asked for more than once. If several people miss the same rule, it's probably missing from
`CONTRIBUTING.md`, so suggest the change there.
