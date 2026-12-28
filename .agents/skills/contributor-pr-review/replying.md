# Replying to contributors

People give us their free time. We want them to feel welcome, to know exactly what's next, and to
come back. We're polite, kind and professional, and we write like colleagues.

**Contents:** [How we sound](#how-we-sound) · [What stays out](#what-stays-out) ·
[Shapes that work](#shapes-that-work) for pull requests · [On issues](#on-issues) ·
[Before you show the draft](#before-you-show-the-draft)

## How we sound

- **Thank them for something specific.** "The before and after pictures made this easy to review"
  tells them what to repeat. "Amazing work!!!" doesn't. One thank-you at the start is enough, and a
  short one at the end of a long review.
- **Know who you're talking to.** Welcome a first contribution. Notice a returning contributor, or
  the third PR this week. Address them by `@handle`, and check it's the right person.
- **Write "we" and "let's".** "Let's cover the async path too", not "you forgot the async path" or
  "how will you handle async?".
- **Say what we checked**, so the praise and the requests both carry weight. "Your new tests fail on
  `main` and pass here" is the most useful sentence in a review.
- **Give each request its reason and its evidence**: the file and line, the input and the wrong
  output, or the sibling that already does it.
- **Say what blocks and what doesn't.** Number the points that must change. Mark the others
  "optional", and mean it.
- **Own our mistakes**: a wrong suggestion, a vague issue, a slow reply, or a check that broke
  because `main` moved. Say sorry once and move on.
- **End with the next step** and who takes it.

Keep it short. A clean PR needs two to four sentences. Match the praise to the work, and don't
repeat the same phrases to someone with several open PRs.

Write plain sentences. No em dashes, no marketing words, no "setup: payoff" sentences, at most one
emoji and usually none.

## What stays out

The repo is public. Leave out other customers and contributors, internal plans and dates, production
details, and how a weakness could be abused. Never guess at someone's motives, skill, gender or use
of AI. Don't promise a merge or release date.

If a PR shows a security problem, tell the maintainer first and reply only when they've decided how.

## Shapes that work

These are starting points with made-up cases. Rewrite them for the PR in front of you.

**Approve**

> Thanks @name, good catch! On `main`, sorting by name puts lowercase names last, and your new test
> fails there. With the change it passes, and I also tried accents and empty names. We'll merge once
> CI is green.

**Ask for changes** (overview, with details inline)

> Welcome to Rhesis, @name, and thanks for your first contribution! The diagnosis is right, and your
> tests fail on `main` and pass here.
>
> Two things before we merge:
>
> 1. **The async path.** `a_load` has the same check at `loader.py:80`, and I get the same
>    `KeyError` there. Let's fix both in this PR.
> 2. **Sign-off.** The DCO check needs a `Signed-off-by` line on each commit. `git rebase --signoff
>    origin/main` and `git push --force-with-lease` adds it.
>
> Optional: `parse_date` in `utils.py` already does this, so calling it would save a few lines.
>
> Happy to help if anything is unclear!

**The problem isn't clear yet**

> Thanks @name! Before we go further, let's pin down when this happens. I couldn't find a way to get
> an empty file name here, since the upload form requires one. Did you run into it? If so, let's add
> that case to the test. If not, let's leave the code as it is, so that a real mistake still
> fails loudly.

**A large change we haven't agreed on**

> Thank you for taking this on, @name. It's clear how much work went into it. Before we review the
> code, let's agree on the approach, because this would change how every page handles its settings.
> The open question for us is what happens to settings people have already saved. Let's settle that
> in #123 first, so you don't have to rework it later.

**Pictures are missing**

> Could we add a before and after picture, in light and dark mode? It's the quickest way for us to
> check a visual change. If the local setup gets in the way, tell us where it stopped and we'll help,
> or we can take them ourselves.

**A repo rule**

> One small thing: we no longer edit `CHANGELOG.md` in PRs, because it's written from the PR
> descriptions at release time. Could we move that line into the description?

If peqy, an old review of ours or our own docs told them otherwise, say that the mix-up is ours.

**They asked us something** (answer first, then only what helps them take the next step)

> Yes, let's keep the date filter there too, @name, and leave out only the project. One thing I noticed
> while trying it: the export builds its own query in `export.py`, so it needs the same change. No rush!

**They disagree with us**

> That's a fair point, @name. I tried your version with 5,000 rows and it's as fast as the one I
> suggested, so let's keep yours.

Or, if the evidence still points the other way:

> Thanks for explaining, @name. I see why you'd keep the check here. The import calls the same function
> without it, though, and still fails on an empty file, so I'd move it into the function. Does that
> work for you?

**Several PRs from one person**

> Thanks for all of these, @name! #1, #2 and #3 add the same check in three places, so let's do it
> once in the shared helper. Could we continue in #1 and close the other two? The rest are
> separate, and we'll go through them one by one.

**A friendly nudge** (after about five quiet days)

> Hi @name, just checking in! This is close. Only the test for the empty case is left, and then we
> can merge. If you're short on time, tell us and we'll gladly finish it, with your name on it.

List exactly what's left each time. A second nudge, about a week later, offers to finish it or close
it for now, and says they can reopen it whenever they like.

**We finished it ourselves**

> I made the last two changes so we can get this in: a rebase onto `main` and the missing blank line.
> Your commits are unchanged. If you keep working on this branch, run `git fetch` and reset to it
> first. Thank you for the fix!

**Decline**

> Thank you for this, @name, and for the clear write-up. We're going to leave it out, because the
> existing date filter already covers this case, and a second one would make the page harder to use.
> I'm sorry we didn't say so in the issue. If you'd like something else to work on,
> #456 is close to what you did here.

Give the real reason, credit what was good, and point to something else only if it fits.

**Merged**

> Merged, thank you @name! Long names are now readable in the table. If you'd like a next step, no
> rush, the export has the same gap.

Offer a follow-up only if it's real and useful. "Merged, thank you!" is fine too.

## On issues

**Someone offers to work on it**

> Thanks @name, we'd love your help with this! I've assigned it to you. `export.py` is a good place to
> start, and the CSV export next to it already handles the same case. `CONTRIBUTING.md` has the setup
> and the sign-off we need on commits. Ask here if you get stuck.

If it changes the design, the database or deletes data, ask for a short plan first:

> Thanks @name! Before you write any code, could you sketch the approach here in a few lines? We need
> to decide what happens to files that are already stored, and it's easier to settle that now.

If someone else has it:

> Thanks for offering, @name! @other is already working on this one. #123 is similar and still free,
> if you'd like it.

**A bug report**

> Thanks for the clear steps, @name! I get the same error on `main`. It happens when the file has no
> header row. Would you like to fix it? If not, no problem, we'll take it from here.

If you can't reproduce it, say what you tried and ask for the one thing that would help most:

> Thanks for reporting this, @name. I tried it on `main` with a file of 10 and of 5,000 rows, and both
> loaded. Could you share the first lines of a file that fails, without any private data?

**A question or an idea**

Answer the question first, then link to the docs. If the docs should have answered it, say that we'll
fix them. For an idea, say whether it fits and what's still open. If we need to think about it, say so.

## Before you show the draft

- Every sentence that states a fact has its evidence in the report, and you ran or read it yourself.
- Every suggestion was tried, or is written as a question.
- The head commit is still the one you reviewed, and nothing you ask for is already done.
- It reads well to someone who is new here and whose first language may not be English.
