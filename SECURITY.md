# Security

## Reporting a problem

Please report a security problem privately through [GitHub's form](https://github.com/Nezreka/SoulSync/security/advisories/new), not in an issue, a pull request or on Discord. Say which version you run, how you run it (Docker, Unraid, from source, the desktop app) and how to see the problem. The answer comes in the same place.

## Which versions get fixes

The newest release. A fix lands on `dev` first and goes out with the next release, so the way to get it is to update.

## What a build is checked for

- Every step of our builds that comes from somebody else is pinned to one exact version, and a test keeps it that way.
- A pull request that brings in a library with a known serious hole is stopped.
- The libraries and the Docker image are looked through every week.
- The release images on Docker Hub and GitHub have a list of what's inside (SBOM) and a record of how they were built (provenance).

Running SoulSync where others can reach it? The in-app help has a page about it ("Reaching SoulSync From Outside"), and [reverse proxy notes](docs/REVERSE_PROXY_SUBPATH.md) are in the repo.
