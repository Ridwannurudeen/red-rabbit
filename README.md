# Red Rabbit

Red Rabbit is an open-source drill for AI coding pipelines. It plants one small, known bug ("rabbit") per acceptance criterion of a Kiro spec inside a throwaway git worktree, proves each rabbit with a held-out witness test, sends it through the project's own gates (example tests, property tests, a headless Kiro reviewer agent), and reports which promises each gate would have let through.

The reviewer runs on Kiro's V3 engine (`chat --v3`), because the V2 engine in kiro-cli 3.5 does not load project agents in headless mode.

## Layout

```
red-rabbit/
├── skeleton/       # Reusable engine — package redrabbit, tests in skeleton/tests/
├── apps/
│   ├── line/       # Pipeline drill, shipped as a Kiro power
│   └── inspector/  # Static review station for humans
├── requirements-dev.txt
├── pyproject.toml  # (skeleton package)
└── .gitignore
```

Each folder has its own README with more detail.

## Status: under construction
