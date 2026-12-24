# Self-hosted render server

Komponist's Android app edits LilyPond projects locally and sends a project
bundle to your own server only when you press **Render**. The server runs the
existing Python core and LilyPond, returns a PDF, and requires a bearer token
on every `/v1` request. It has no accounts, no public registration, and no
Docker requirement.

## What it does

- `POST /v1/render?main=path/to/main.ly` with `Content-Type: application/zip`
  and `Authorization: Bearer <token>`. The zip contains the main `.ly` file
  and any `\include` files or assets in relative paths. The response is a job
  with an `id` and `status` (`queued`, `running`, `done`, or `error`).
- `GET /v1/jobs/<id>` returns the job status, LilyPond errors/log, and
  `pdf_url` when done.
- `GET /v1/jobs/<id>/pdf` downloads the PDF after a successful render.
- `GET /healthz` returns `{"status":"ok"}` for a reverse proxy check; it
  exposes no project data and needs no token.
- Finished PDFs are cached by content hash under the server's data directory.
  Job records live in memory; after a restart, resubmitting the same bundle
  hits the PDF cache immediately.

FastAPI's interactive docs are disabled on purpose. Requests and responses
are JSON, with limits on upload size, uncompressed size, file count, queue
length, and LilyPond runtime.

## Install on a Linux VPS (no Docker)

Requirements: Python 3.11+, LilyPond 2.26 (scores declare
`\version "2.26.0"`), and a TLS reverse proxy such as Caddy or nginx. The app
only speaks HTTP on loopback; put TLS in front of it — the Android app requires
an `https://` URL so the token never crosses the network in clear text.

1. Install Python 3 and the official LilyPond 2.26 binary, then create a
   dedicated service user and install Komponist in a virtualenv. Distro
   packages are often older (Ubuntu 24.04 ships 2.24, which rejects 2.26
   scores), so use the relocatable Linux tarball from the LilyPond release:

   ```bash
   sudo apt-get update
   sudo apt-get install -y python3 python3-venv curl
   curl -fsSL -o /tmp/lilypond.tar.gz \
       'https://gitlab.com/lilypond/lilypond/-/releases/v2.26.0/downloads/lilypond-2.26.0-linux-x86_64.tar.gz'
   sudo mkdir -p /opt/lilypond
   sudo tar -xzf /tmp/lilypond.tar.gz -C /opt/lilypond --strip-components=1
   sudo useradd --system --home-dir /var/lib/komponist \
       --shell /usr/sbin/nologin komponist
   sudo install -d -m 0755 -o root -g root /opt/komponist
   sudo cp -r . /opt/komponist/app
   sudo python3 -m venv /opt/komponist/venv
   sudo /opt/komponist/venv/bin/pip install '/opt/komponist/app[server]'
   /opt/lilypond/bin/lilypond --version
   ```

   The unit puts `/opt/lilypond/bin` on `PATH`; for a foreground run use
   `PATH=/opt/lilypond/bin:$PATH`. If the tarball reports missing system
   libraries, install your distribution's `fontconfig`, `freetype`, and Guile
   runtime packages. The `server` extra is only FastAPI and Uvicorn; the
   desktop Qt extra is not needed on the server.

2. Create the token file. It is readable by systemd (root) and not by the
   service user; the unit starts with `EnvironmentFile=`.

   ```bash
   sudo install -d -m 0750 -o root -g root /etc/komponist
   printf 'KOMPONIST_SERVER_TOKEN=%s\n' "$(openssl rand -hex 32)" \
       | sudo tee /etc/komponist/server.env >/dev/null
   sudo chmod 0600 /etc/komponist/server.env
   ```

   The token must be at least 16 characters; 32 random bytes encoded as hex is
   recommended.

3. Install and start the systemd unit. It runs on `127.0.0.1:8765`, stores
   cache/temp files in `/var/lib/komponist`, and applies filesystem,
   capability, memory, task, and loopback-only network sandboxing:

   ```bash
   sudo install -m 0644 deploy/komponist-server.service \
       /etc/systemd/system/komponist-server.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now komponist-server.service
   sudo systemctl status komponist-server.service
   ```

   `IPAddressDeny=any` with `IPAddressAllow=localhost` requires a modern
   systemd/cgroup v2 host. It keeps uploaded LilyPond/Scheme code from making
   outbound connections while still allowing the local reverse proxy. Adjust
   it only if your systemd does not support address filtering.

4. Put TLS in front. A minimal Caddy site is:

   ```caddyfile
   komponist.example.org {
       reverse_proxy 127.0.0.1:8765
   }
   ```

   Open only 80/443 in the firewall; port 8765 stays on loopback.

5. Generate the Android bundle by zipping a project directory whose main file
   is `main.ly` (or pass another `main`), then smoke-test the endpoint:

   ```bash
   export TOKEN='paste-token-from-server.env'
   curl -fsS https://komponist.example.org/healthz
   curl -fsS -X POST \
       -H "Authorization: Bearer $TOKEN" \
       -H 'Content-Type: application/zip' \
       --data-binary @bundle.zip \
       'https://komponist.example.org/v1/render?main=main.ly'
   ```

   Poll the returned `id` with the same Authorization header, then fetch its
   `pdf_url`.

In the Android app, open **Settings**, enter `https://komponist.example.org`
and the same token, and it is stored encrypted with a key in the Android
Keystore.

## Configuration

Set these in `/etc/komponist/server.env` (or the service environment) and
restart the unit:

| Variable | Default | Meaning |
| --- | --- | --- |
| `KOMPONIST_SERVER_TOKEN` | required | Bearer token for all `/v1` routes |
| `KOMPONIST_SERVER_TOKEN_FILE` | — | Read the token from a file instead |
| `KOMPONIST_SERVER_HOST` | `127.0.0.1` | Bind address |
| `KOMPONIST_SERVER_PORT` | `8765` | Listen port |
| `KOMPONIST_SERVER_DATA` | XDG data dir | Cache and temp directory |
| `KOMPONIST_SERVER_WORKERS` | `2` | Concurrent LilyPond processes |
| `KOMPONIST_SERVER_MAX_ACTIVE` | `max(workers*2, 4)` | Queued+running job cap; excess gets `429` |
| `KOMPONIST_SERVER_MAX_UPLOAD_MB` | `20` | Compressed upload limit |
| `KOMPONIST_SERVER_MAX_UNCOMPRESSED_MB` | `50` | Extracted bundle limit |
| `KOMPONIST_SERVER_MAX_FILES` | `500` | Zip entry limit |
| `KOMPONIST_SERVER_RENDER_TIMEOUT` | `180` | Seconds per LilyPond run |
| `KOMPONIST_SERVER_KEEP_JOBS` | `200` | Completed job records kept in memory |

`komponist serve --host/--port/--data-dir/--workers` overrides the matching
bind/storage options for a foreground run; the token is accepted only from the
environment or token file, never as a command-line argument.

## Security model

- The upload is treated as untrusted data. Zip paths are checked for absolute
  paths, `..`, hidden components, symlinks, duplicates, entry count, and both
  compressed and uncompressed size limits. Extraction streams with a hard cap.
- LilyPond and its embedded Scheme run as the unprivileged `komponist` user in
  the systemd sandbox above. Server environment variables are stripped from
  the LilyPond process so the token file/value is not visible to it.
- The bearer token uses a constant-time comparison. There is no browser UI or
  unauthenticated API surface beyond `/healthz`.
- A token is shared trust: anyone with the token can consume compile slots.
  Keep it out of shell history/logs, rotate it if a device is lost, and use
  your reverse proxy's rate limiting if the endpoint is exposed widely.
- Anything a LilyPond file can access as the service user is within the trust
  boundary of people who can upload; the sandbox keeps that boundary small.
