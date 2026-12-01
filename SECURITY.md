# Security

Do not include credentials, deployment identifiers, chat content, uploaded images or databases in public reports. Report suspected security vulnerabilities privately through the repository's GitHub security-reporting channel when available, or contact the maintainer through an established private channel before sharing details.

For operational security, authentication, secret storage, state handling and recovery, see [the security guide](docs/security.md). Application volumes require their own backup policy; credential backup does not back up user data.

Model output is untrusted. The assistant does not execute generated cloud commands. Keep source tools read-only, preserve the validator's network isolation and review changes that introduce network access or new actions.
