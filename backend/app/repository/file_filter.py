"""Allow only text source and configuration formats. Paths are already normalized."""

from fnmatch import fnmatchcase
from pathlib import PurePosixPath

SKIP_DIRS = {
    ".git",
    ".svn",
    ".hg",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "venv",
    ".venv",
    "env",
    "node_modules",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    ".vscode",
    ".idea",
    "out",
    "bin",
    "obj",
    "vendor",
    "__macosx",
    "coverage",
    "htmlcov",
    "site-packages",
    ".cache",
    ".tox",
    ".gradle",
    "bower_components",
    ".ssh",
    ".aws",
    "private_docs",
    ".vercel",
    ".terraform",
    ".yarn",
}
SKIP_FILES = (
    "*.min.*",
    "*.bundle.*",
    "*.generated.*",
    "*.g.*",
    "*.pb.go",
    "*_pb2*.py",
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "go.sum",
    ".env*",
    "*credentials*",
    "*secret*",
    "id_rsa*",
    "service-account*.json",
    "serviceaccount*.json",
    "firebase-adminsdk*.json",
    "*.tfvars",
    "*.d.ts",
)
LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".astro": "Astro",
    ".java": "Java",
    ".kt": "Kotlin",
    ".swift": "Swift",
    ".dart": "Dart",
    ".rb": "Ruby",
    ".go": "Go",
    ".rs": "Rust",
    ".cs": "C#",
    ".php": "PHP",
    ".c": "C",
    ".cpp": "C++",
    ".h": "C",
    ".hpp": "C++",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".less": "Less",
    ".sql": "SQL",
    ".md": "Markdown",
    ".rst": "reStructuredText",
    ".txt": "Text",
    ".json": "JSON",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".toml": "TOML",
    ".ini": "INI",
    ".cfg": "Config",
    ".conf": "Config",
    ".xml": "XML",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".proto": "Protobuf",
    ".prisma": "Prisma",
    ".gradle": "Gradle",
    ".mod": "Go Modules",
    ".tf": "Terraform",
}
SPECIAL = {
    "readme": "Text",
    "license": "Text",
    "dockerfile": "Dockerfile",
    "makefile": "Makefile",
    "gemfile": "Ruby",
    "procfile": "Config",
    "pipfile": "TOML",
}


def source_language(path: str, excludes: tuple[str, ...] = ()) -> str | None:
    name = PurePosixPath(path.casefold())
    if SKIP_DIRS.intersection(name.parts[:-1]):
        return None
    if any(fnmatchcase(name.name, glob) for glob in SKIP_FILES):
        return None
    for pattern in excludes:
        pattern = pattern.casefold().strip().rstrip("/")
        if pattern and (
            fnmatchcase(str(name), pattern)
            or any(fnmatchcase(part, pattern) for part in name.parts)
            or str(name).startswith(pattern + "/")
        ):
            return None
    return SPECIAL.get(name.name, LANGUAGES.get(name.suffix))
