# Contributing to RatchetLoop

Thank you for your interest in contributing to **RatchetLoop**!

## Development Setup

```bash
git clone https://github.com/liuhaodongliu990-cmyk/RatchetLoop.git
cd RatchetLoop
python -m pip install -e ".[dev]"
python -m pytest -v
```

## Dogfooding Constitutional Ratchet Principles

Contributions to RatchetLoop should embody the paradigm itself:

1. **First-Principles PRs**: State the broken invariant and root cause (not just symptoms) in your PR description.
2. **Counterfactual Tests**: Every bug fix or new invariant check must include a regression test that fails before the change and passes after.
3. **Zero External Dependencies Where Stdlib Suffices**: Keep the runtime dependency surface minimal (`PyYAML` only) so control planes stay deterministic, offline-capable, and easy to audit.
4. **Cross-Platform Hygiene**: Ensure tests pass on Linux, macOS, and Windows (especially Git worktree paths, link cleanup, and LF line endings).
5. **Security & Zero Leakage**: Never commit real API keys, private configs, or binary artifacts.

## License

By contributing to RatchetLoop, you agree that your contributions will be licensed under the [Apache-2.0 License](LICENSE).
