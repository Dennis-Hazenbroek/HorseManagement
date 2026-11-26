# Generic horse management web interface

The web interface reuses the accounts in `~/.generic_horse_management_auth.json`.
Viewers can browse records; editors can add and edit horses, record departures,
return horses, and import CSV files. Signed-in users can export CSV files. The
browser does not receive access to the data until sign-in.

CSV exports include active and departed horses, with a `Status` column and the
horse profile and departure/return details. Import files should use the headers
from an export and be no larger than 64 KB. Editors can append imported records
or choose to overwrite all active and departed records after confirming the
choice. Appending fails if an imported active horse already exists.

## Start the application

If the account file has not been created, run `python3 horse_management.py`
once and complete the account setup. Then start the web server:

```sh
python3 horse_web.py
```

The app listens on `127.0.0.1:8000` and reads `horses.json` beside the script.
Run it as the same operating-system user that can access the existing account
file and horse data.

## Make it available over the internet

Use a domain whose DNS points to this server, and put an HTTPS reverse proxy in
front of the app. For example, a basic Caddy site configuration is:

```caddy
horses.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Caddy can obtain and renew the HTTPS certificate when the domain resolves to
the server and ports 80 and 443 are reachable. Expose only the proxy's HTTPS
port to the internet; do not expose port 8000 or run the Python app on a public
interface. The app sets secure, HTTP-only session cookies by default and checks
CSRF tokens on changes.

The API requires the proxy to send `X-Forwarded-Proto: https`; Caddy does this
by default. Do not let untrusted clients reach the Python port directly or
allow them to set proxy headers. Do not use `--insecure-local-http` for an
internet deployment. It is only for testing from the same machine over plain
HTTP. Sessions expire after eight hours and are cleared when the web process
restarts. Add or manage user accounts with the original command-line program.
