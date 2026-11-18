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
│   └── inspector/             # Application 2: a static review station for humans
│       └── README.md
├── requirements-dev.txt
├── .gitignore
└── README.md
```

## Rules

- `skeleton/` contains the `redrabbit` package and its tests. It is the reusable engine shared by all applications.
- `apps/line/` is the pipeline drill application, shipped as a Kiro power.
- `apps/inspector/` is a static review station for human readers.
- Every folder has its own README.
- The `skeleton/` package never imports from `apps/`. Dependencies only flow upward: apps import from `redrabbit`, never the reverse.
