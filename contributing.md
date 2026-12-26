# Contributing

Use a feature branch and keep changes focused. Start with the
[build prerequisites](readme.md#run-the-linux-development-build).
Run `npm ci` and `npm run build` for renderer changes. For desktop changes,
run `./setup.sh`, `.execute/djinn.an inspect` and
`.execute/djinn.an build linux`. Exercise the changed behavior in the
resulting bundle with a temporary profile. Include the commands and
results in your pull request.

Keep keys, credentials, local SDK paths, personal profiles and packaged
outputs outside Git. Use synthetic data in tests. Preserve applicable
licenses when adding assets or dependencies. Report suspected credentials
or security issues privately to the maintainers without reproducing values
in a public issue.
