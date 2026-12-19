"""Resolve only unambiguous project imports; retain unresolved specifiers as evidence."""

import json
import posixpath
import re
import tomllib
from collections import Counter
from pathlib import PurePosixPath

from app.repository.zip_handler import Source

FRAMEWORKS = {
    "fastapi": "FastAPI",
    "flask": "Flask",
    "django": "Django",
    "sqlalchemy": "SQLAlchemy",
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "vite": "Vite",
    "express": "Express",
    "fastify": "Fastify",
    "@nestjs/core": "NestJS",
    "@angular/core": "Angular",
    "svelte": "Svelte",
    "prisma": "Prisma",
    "@prisma/client": "Prisma",
    "sequelize": "Sequelize",
    "mongoose": "Mongoose",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "tailwindcss": "Tailwind CSS",
    "pydantic": "Pydantic",
    "laravel/framework": "Laravel",
    "sqlmodel": "SQLModel",
}
JS_EXTENSIONS = (
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".json",
    ".vue",
    ".svelte",
)
CONFIG = {
    "Config",
    "TOML",
    "JSON",
    "YAML",
    "INI",
    "XML",
    "Text",
    "Dockerfile",
    "Makefile",
}
DOCS = {"Markdown", "reStructuredText"}
ENTRY_STEMS = {
    "app",
    "main",
    "index",
    "server",
    "manage",
    "wsgi",
    "asgi",
    "__main__",
    "cli",
    "run",
}


def resolve(path: str, language: str, name: str, files: dict[str, Source]) -> str | None:
    parent = posixpath.dirname(path)
    if language == "Python":
        module = name.lstrip(".")
        dots = len(name) - len(module)
        component = module.replace(".", "/")
        if dots:
            roots = [posixpath.normpath(posixpath.join(parent, "../" * (dots - 1), component))]
        else:
            roots = [component, "src/" + component]
        candidates = {root + suffix for root in roots for suffix in (".py", "/__init__.py", ".pyi")}
    elif language in ("JavaScript", "TypeScript") and name.startswith(("./", "../")):
        base = posixpath.normpath(posixpath.join(parent, name))
        candidates = {base, *[base + ext for ext in JS_EXTENSIONS]}
        candidates.update(posixpath.join(base, "index" + ext) for ext in JS_EXTENSIONS)
        if base.endswith(".js") and language == "TypeScript" and base not in files:
            candidates.update((base[:-3] + ".ts", base[:-3] + ".tsx"))
    else:
        return None
    matches = {item for item in candidates if item != path and item in files}
    return next(iter(matches)) if len(matches) == 1 else None


def _manifest(filename: str, content: str):
    declared = []
    main = None
    try:
        if filename == "package.json":
            manifest = json.loads(content)
            for key in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(manifest.get(key), dict):
                    declared.extend(manifest[key])
            if isinstance(manifest.get("main"), str):
                main = manifest["main"]
        elif filename.startswith("requirements") and filename.endswith(".txt"):
            declared = content.splitlines()
        elif filename == "pyproject.toml":
            manifest = tomllib.loads(content)
            declared.extend(manifest.get("project", {}).get("dependencies", []))
            declared.extend(manifest.get("tool", {}).get("poetry", {}).get("dependencies", {}))
    except (RecursionError, ValueError, AttributeError, TypeError, OverflowError):
        return set(), None
    # Only retain package names, not URLs that may include auth credentials.
    names = {
        match.group(0)
        for raw in declared
        if isinstance(raw, str)
        if (match := re.match(r"(?:@[\w.-]+/)?[\w.-]+", raw.strip()))
    }
    return names, main


def summarize(
    files: dict[str, Source],
    imports: dict[str, dict[str, str | None]],
    models,
    stats,
    errors,
):
    languages = Counter(source.language for source in files.values())
    code = {key: value for key, value in languages.items() if key not in CONFIG | DOCS}
    primary = max(code or languages, key=(code or languages).get)
    modules, entry, packages, configs = set(), set(), set(), []
    for path, source in files.items():
        name = PurePosixPath(path)
        if len(name.parts) > 1:
            modules.add(name.parts[0])
        if source.language in CONFIG:
            configs.append(path)
        if source.language in code and name.stem.lower() in ENTRY_STEMS:
            entry.add(path)
        deps, main = _manifest(name.name, source.content)
        packages.update(deps)
        if main:
            candidate = posixpath.normpath(str(name.parent / main))
            if candidate in files:
                entry.add(candidate)
        for spec, target in imports.get(path, {}).items():
            if target or spec.startswith((".", "/")):
                continue
            if source.language == "Python":
                packages.add(spec.partition(".")[0])
            else:
                parts = spec.split("/")
                packages.add("/".join(parts[:2]) if spec.startswith("@") else parts[0])
    frameworks = sorted(
        {FRAMEWORKS[name.lower()] for name in packages if name.lower() in FRAMEWORKS}
    )
    warnings = [
        (
            "Static analysis covers Python, JavaScript and TypeScript. Dynamic calls, route prefixes, "
            "aliases and external modules may be unresolved. Entry points and database models are candidates."
        )
    ]
    if errors:
        warnings.append(
            f"{len(errors)} file(s) had syntax errors. Their parsed metadata may be partial."
        )
    if any(len(group) > 500 for group in (modules, entry, packages, configs)):
        warnings.append("Overview lists are limited to 500 items per category.")
    return (
        primary,
        frameworks,
        {
            "languages": dict(languages),
            "modules": sorted(modules)[:500],
            "entry_points": sorted(entry)[:500],
            "configs": sorted(configs)[:500],
            "dependencies": sorted(packages)[:500],
            "models": models,
            "stats": stats,
            "warnings": warnings,
            "parse_errors": sorted(errors),
        },
    )
