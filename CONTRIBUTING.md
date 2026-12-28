# Contributing to Rhesis

Thank you for your interest in contributing to Rhesis! This guide will help you get started quickly.

## Quick Start

1. **Fork and clone the repository:**
```bash
git clone https://github.com/YOUR_USERNAME/rhesis.git
cd rhesis
```

2. **Set up local development environment:**
```bash
./rh dev init         # Initialize env files (one-time setup) - apps/backend/.env and apps/frontend/.env.local
./rh dev up           # Start dev infrastructure (postgres + redis)
./rh dev backend      # Start backend server (auto-login enabled)
./rh dev worker       # Start worker for background tasks
./rh dev frontend     # Start frontend server
```

3. **Access the application** at http://localhost:3000

Run `./rh dev` to see all available commands.

- [Development Setup](https://docs.rhesis.ai/development/contributing/development-setup) — Full environment setup guide, including LLM access options and mock servers
- [Coding Standards](https://docs.rhesis.ai/development/contributing/coding-standards) — Python and TypeScript standards

## Component Guides

Each component has its own detailed contributing guide:

- [SDK Contributing Guide](sdk/CONTRIBUTING.md)
- [Backend Contributing Guide](apps/backend/CONTRIBUTING.md)
- [Frontend Contributing Guide](apps/frontend/CONTRIBUTING.md)

## Before You Start

**Agree on large changes first.** If your change is large, adds a dependency or a setting, or touches the database or the architecture, open an issue or comment on an existing one before you write the code. We'll settle the approach there, so you don't have to redo work later. Small fixes can go straight to a pull request.

**Show the problem.** Tell us how to reproduce it, and add a test that fails without your change. If you're guarding against bad input, tell us where that input comes from.

**Follow what's already there.** Most things have been done here before, so use the closest existing example as your template, whether it's an integration, an endpoint, a page or a test. In the web app, build with the [components we have](apps/frontend/AGENTS.md#reuse-the-ui-we-have). If yours has to work differently, tell us why in the description.

**Add pictures for visual changes.** Show before and after, in light and dark mode. A short video helps when the change is about interaction. If you can't run the app locally, tell us where you got stuck and we'll help.

## Development Workflow

1. **Create a feature branch:**
```bash
git checkout -b feature/your-feature-name
```

2. **Enable pre-commit hooks:**
```bash
uvx pre-commit install
```

3. **Make your changes** and run checks:
```bash
make format && make lint && make test
```
> Run `make` commands from `apps/backend/` or `sdk/` directories.

4. **Commit your changes:**
```bash
git commit -s -m "feat: your descriptive commit message"
```
> `-s` adds the [sign-off](#developer-certificate-of-origin-dco) that every commit needs.

5. **Push and create a Pull Request:**
```bash
git push origin feature/your-feature-name
.github/pr
```

## Commit Guidelines

We follow [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>[optional scope]: <description>
```

**Types:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`

## Pull Request Checklist

- [ ] Code follows our coding standards
- [ ] Tests added/updated for changes
- [ ] Documentation updated if needed
- [ ] Pictures added if anything on screen changes
- [ ] The description says what changes for users (see [Changelogs](#changelogs))
- [ ] All CI checks pass

## How We Review

We aim to reply within two days. If you haven't heard from us by then, please leave a comment. Checks on pull requests from forks wait for our approval after every push, so it's normal if yours don't start right away.

[This list](.agents/skills/contributor-pr-queue/SKILL.md#4-rank) shows how we decide what to review first.

We use AI to help us review. An AI reviewer called peqy comments on most pull requests first, and we also use AI to check changes and draft replies. A maintainer decides what we ask for and what we merge. Please fix each point peqy raises, or reply to it and say why no change is needed. If peqy and a maintainer disagree, follow the maintainer. You're welcome to use AI too, as long as you understand the change and have tested it.

## Changelogs

Please don't edit a `CHANGELOG.md`. When we cut a release, an AI model writes the changelogs from each pull request's description and diff. Before they're published, code checks the names in them, and we read the breaking changes and upgrade steps.

So your description matters: say what changes for users, meaning what happened before, what happens now, and whether anything breaks. If people who host Rhesis themselves have to do something, add the steps under `### Upgrading a self-hosted deployment`.

## Questions or Need Help?

- Check our [documentation](https://docs.rhesis.ai)
- Join our [Discord](https://discord.rhesis.ai)
- Create an [issue](https://github.com/rhesis-ai/rhesis/issues)
- Email us at support@rhesis.ai

---

## Legal Notice

By contributing to this project, you confirm that you have authored the content, have the necessary rights, and that your contribution may be provided under the project's [MIT License](LICENSE).

### Developer Certificate of Origin (DCO)

Every commit must be signed off, certifying that you have the right to submit it under the project's open source license. We follow the [Developer Certificate of Origin (DCO)](https://developercertificate.org/) used by the Linux Foundation. The `DCO` check runs on every pull request and blocks the merge if any commit is missing its sign-off.

**Sign your commits** using the `-s` flag:

```bash
git commit -s -m "feat: add new feature"
```

This adds a `Signed-off-by` line to your commit:
```
Signed-off-by: Your Name <your.email@example.com>
```

Ensure your Git config matches:
```bash
git config user.name "Your Name"
git config user.email "your.email@example.com"
```

To add the sign-off to commits you have already made, rebase over them and push the result:

```bash
git rebase --signoff origin/main
git push --force-with-lease
```

---

Thank you for contributing to Rhesis!
