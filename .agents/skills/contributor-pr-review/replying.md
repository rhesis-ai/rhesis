# Replying to contributors

People give us their free time. We want them to feel welcome, to know exactly what's next, and to
come back. We're polite, kind and professional, and we write like colleagues.

**Contents:** [How we sound](#how-we-sound) · [What stays out](#what-stays-out) ·
[Shapes that work](#shapes-that-work) for pull requests · [On issues](#on-issues) ·
[Before you show the draft](#before-you-show-the-draft)

## How we sound

- **Thank them for something specific.** "The before and after pictures made this easy to review"
  tells them what to repeat. "Amazing work!!!" doesn't. Once is enough, plus a short thank-you at the
  end of a long review.
- **Know who you're talking to.** Welcome a first contribution, and notice a returning contributor.
  Address them by `@handle`, and check it's the right person. Don't repeat the same phrases to
  someone with several open PRs.
- **Write "we" and "let's".** "Let's cover the async path too", not "you forgot the async path" or
  "how will you handle async?". Write "we ran" and "we tried" too. "I" is only for what the person
  posting did themselves, because an AI may have done the check.
- **Say what we checked.** "Your new tests fail on `main` and pass here" is the most useful sentence
  in a review.
- **Give each request its reason and its evidence**: the file and line, the input and the wrong
  output, or the sibling that already does it.
- **Say what blocks and what doesn't.** Number the points that must change. Mark the others
  "optional", and mean it.
- **Own our mistakes**, such as a wrong suggestion, a slow reply, or a check that broke because `main`
  moved. Say sorry once and move on.
- **End with the next step** and who takes it.

Keep it short. A clean PR needs two to four sentences. Write plain sentences, with no em dashes, no
marketing words, no "setup: payoff" sentences, and at most one emoji.

## What stays out

The repo is public. Leave out customers, remarks about other contributors, internal plans and dates,
production details, and how a weakness could be abused. If a PR shows a security problem, tell the maintainer
first and reply only when they've decided how. Never guess at someone's motives, skill, gender or use
of AI. Don't promise a merge or release date.

## Shapes that work

These are starting points with made-up cases. Rewrite them for the PR in front of you.

**Approve**

> Thanks @name, good catch! On `main`, sorting by name puts lowercase names last, and your new test
> fails there. With the change it passes, and we also tried accents and empty names. We'll merge once
> CI is green.

**Ask for changes** (overview, with details inline)

> Welcome to Rhesis, @name, and thanks for your first contribution! The diagnosis is right, and your
> tests fail on `main` and pass here.
>
> Two things before we merge:
>
> 1. **The async path.** `a_load` has the same check at `loader.py:80`, and we get the same
>    `KeyError` there. Let's fix both in this PR.
> 2. **Sign-off.** The DCO check needs a `Signed-off-by` line on each commit. `git rebase --signoff
>    origin/main` and `git push --force-with-lease` adds it.
>
> Optional: `parse_date` in `utils.py` already does this, so calling it would save a few lines.
>
> Happy to help if anything is unclear!

**The problem isn't clear yet**

> Thanks @name! Before we go further, let's pin down when this happens. We couldn't find a way to get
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

> Yes, let's keep the date filter there too, @name, and leave out only the project. While trying it we
> noticed that the export builds its own query in `export.py`, so it needs the same change. No rush!

**They disagree with us**

> That's a fair point, @name. We tried your version with 5,000 rows and it's as fast as the one we
> suggested, so let's keep yours.

Or, if the evidence still points the other way:

> Thanks for explaining, @name. It makes sense to want the check here. The import calls the same
> function without it, though, and still fails on an empty file, so let's move it into the function.
> Does that work for you?

**Several PRs from one person**

> Thanks for all of these, @name! #1, #2 and #3 add the same check in three places, so let's do it
> once in the shared helper. Could we continue in #1 and close the other two? The rest are
> separate, and we'll go through them one by one.

**A friendly nudge**

> Hi @name, just checking in! This is close. Only the test for the empty case is left, and then we
> can merge. If you're short on time, tell us and we'll gladly finish it, with your name on it.

**We finished it ourselves**

> We made the last two changes to get this in: a rebase onto `main` and the missing blank line.
> You're still the author of your commits. If you keep working on this branch, run `git fetch` and
> reset to it first. Thank you for the fix!

**Decline**

> Thank you for this, @name, and for the clear write-up. We're going to leave it out, because the
> existing date filter already covers this case, and a second one would make the page harder to use.
> Sorry that we didn't say so in the issue. If you'd like something else to work on,
> #456 is close to what you did here.

Give the real reason, credit what was good, and point to something else only if it fits.

**Merged**

> Merged, thank you @name! Long names are now readable in the table. If you'd like a next step, no
> rush, the export has the same gap.

Offer a follow-up only if it's real and useful. "Merged, thank you!" is fine too.

## On issues

**Someone offers to work on it**

> Thanks @name, we'd love your help with this! It's assigned to you now. `export.py` is a good place to
> start, and the CSV export next to it already handles the same case. `CONTRIBUTING.md` has the setup
> and the sign-off we need on commits. Ask here if you get stuck.

If we need a plan first:

> Thanks @name! Before you write any code, could you sketch the approach here in a few lines? We need
> to decide what happens to files that are already stored, and it's easier to settle that now.

If someone else has it:

> Thanks for offering, @name! @other is already working on this one. #123 is similar and still free,
> if you'd like it.

**A bug report**

> Thanks for the clear steps, @name! We get the same error on `main`. It happens when the file has no
> header row. Would you like to fix it? If not, no problem, we'll take it from here.

If you can't reproduce it, say what you tried and ask for the one thing that would help most:

> Thanks for reporting this, @name. We tried it on `main` with a file of 10 and of 5,000 rows, and both
> loaded. Could you share the first lines of a file that fails, without any private data?

**A question or an idea**

Answer the question first, then link to the docs, and say we'll fix them if they should have answered
it. For an idea, say whether it fits and what's still open, or that we need to think about it.

## Before you show the draft

- Each fact has its evidence in the report, and each suggestion was tried or is written as a question.
- Nothing you ask for is already done, or goes against what we told them before.
- It reads well to someone who is new here and whose first language may not be English.
