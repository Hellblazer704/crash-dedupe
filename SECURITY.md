# Security

Please report a vulnerability privately with "Report a vulnerability" on the repository's Security
tab, not in a public issue.

What to know when you run the service:

- Stack traces can hold private data such as names, tokens and file paths. The service stores one
  full example for each distinct trace and the first 1,000 characters of each message. It does not
  remove private data.
- A project key can only send events. The admin token can read and change everything, and there are
  no user accounts.
- The service speaks plain HTTP. Put a proxy with TLS in front of it.
