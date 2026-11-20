# Repository Structure

```
red-rabbit/
├── skeleton/                  # Reusable engine (package: redrabbit)
│   ├── redrabbit/             # Library source
│   ├── tests/                 # Engine tests
│   ├── pyproject.toml
│   └── README.md
├── apps/
│   ├── line/                  # Application 1: the pipeline drill, shipped as a Kiro power
│   │   └── README.md
│   └── guarddrill/            # Application 2: Guard Drill, drills a team's own Kiro guards
│       └── README.md
├── requirements-dev.txt
├── .gitignore
├── .gitattributes
├── LICENSE
└── README.md
```

## Rules

- `skeleton/` contains the `redrabbit` package and its tests. It is the reusable engine shared by all applications.
- `apps/line/` is the pipeline drill application, shipped as a Kiro power.
- `apps/guarddrill/` is Guard Drill, which drills a team's own Kiro guards (workspace hooks, agent permission rules, git hooks layer).
- Every folder has its own README.
- The `skeleton/` package never imports from `apps/`. Dependencies only flow upward: apps import from `redrabbit`, never the reverse.
