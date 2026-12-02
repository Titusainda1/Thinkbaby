# Railway deployment

This config deploys Thinkbaby as one Railway web service. Use the Railway
assigned domain only where hosting it is authorized; do not use alternate
domains to get around network filtering.

## Set up the service

1. Connect this repository to a Railway project and deploy it. Railway uses
   `railway.json` to install the Python requirements and start Gunicorn. The
   start command expands Railway's injected `PORT` before binding the server.
2. Add a Railway volume to the web service with mount path `/data`.
3. Set these service variables:

   | Variable | Value |
   | --- | --- |
   | `THINKBABY_DATABASE` | `/data/thinkbaby.sqlite3` |
   | `THINKBABY_UPLOAD_FOLDER` | `/data/uploads` |
   | `THINKBABY_HTTPS` | `1` |
   | `THINKBABY_SECRET_KEY` | A private random secret, generated with `python -c "import secrets; print(secrets.token_hex(32))"` |
   | `SCRAMJET_WISP_URL` | Optional override for the default `wss://wisp.terbiumon.top/wisp/` endpoint |
   | `STRIPE_SECRET_KEY` | Optional; set only after Stripe checkout is ready. Keep it private. |
   | `STRIPE_PRICE_ID` | Optional Stripe subscription price ID; set when checkout is ready. |

   Keep the secret out of source control and do not share it in chat. The
   volume is required because the service's filesystem is otherwise ephemeral;
   without it, users, messages, profile images, and custom emojis may be lost
   on redeploy. Keep both the database and upload folder on the volume. If the
   legacy `instance/uploads` folder is still available at startup, Thinkbaby
   copies missing files into the persistent upload folder without overwriting
   files already there.
4. Deploy again after adding the volume and variables. In the deployed service,
   initialize the first owner account with `flask --app app init-owners`.
   Set a unique password when prompted. The local development database is not
   copied to Railway.
   Public registration is enabled: anyone who can reach the approved site URL
   can create a Member account. Email is optional, stored privately, and not
   used for verification or email delivery.
   The first deployment with the staff-application update runs a one-time
   migration that demotes existing non-owner Admin, Moderator, and Trial Mod
   accounts to Member without deleting accounts or content. Future promotions
   are made when Titus reviews applications.
   To change an existing owner's password, run
   `flask --app app reset-owner-password --username Titus` in the Railway
   service shell (replace `Titus` with the configured owner username). Enter
   the new password at the hidden prompt; do not put it in a command or source
   file.
5. The signed-in `/browser-games/` page loads the GN-Math catalog metadata.
   Games with a verified direct HTTPS source are opened in a sandboxed frame;
   games that do not allow direct embedding remain visible but disabled. Game
   files are not hosted or proxied by Thinkbaby and remain subject to their
   original rights and license terms.
6. The optional `/web-browser/` page uses
   `wss://wisp.terbiumon.top/wisp/` by default. Set `SCRAMJET_WISP_URL` only to
   override it. The Wisp URL is public client-side configuration, not a secret.
   Use only a Wisp endpoint and game destinations authorized by the school and
   the endpoint operator.
7. Enable the Railway-provided domain only after confirming the service and
   domain are allowed by the network administrator. If access is blocked,
   request an allowlist exception from that administrator.

## Rebuilding the web-browser assets

The compiled Scramjet assets are checked in under `static/scramjet/`, so the
Railway Python service does not need Node.js at runtime. To regenerate them,
use Node.js 22.12 or newer, or Node.js 24 or newer:

```sh
cd browser_proxy
npm ci
npm run build
```

The integrated application is licensed under AGPL-3.0-only. See `LICENSE` and
the in-app Licenses page for the license text and component notices.

Do not add secrets or database files to this repository.
