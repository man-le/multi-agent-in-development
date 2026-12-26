# Data access in .NET

- SQL always uses parameters. Never build it from text.
- Queries live in repository classes, not in controllers.
- Pass a CancellationToken through every async call.
