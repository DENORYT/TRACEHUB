# Run Tracefield as a paid course

This release is designed for **one application instance with a persistent local SQLite volume**. Students preview the first lesson and the syllabus, create an account, and buy access to the remaining lessons, tests, practice cases, downloads, flashcards and notebook. Existing local workspaces stay in the database; use the same browser to register the guest workspace you want to keep. Notebook AI uses the student's provider quota.

## Bring up a staging site

1. Provision a host with Docker Compose, a persistent disk, and a DNS name pointing at the host. Permit incoming TCP 80 and 443. Do not publish the application's port 8174; the included Caddy service terminates HTTPS.
2. Copy `.env.example` to `.env`. Set `TRACEFIELD_DOMAIN` to the hostname without a scheme and set a persistent signing secret. Generate the latter privately with `python -c "import secrets; print(secrets.token_hex(32))"`. Protect this file as a secret.
3. In Stripe **test mode**, create a product and **one-time** Price in your chosen currency. Configure the checkout price, business details, receipt settings, payment terms and refund policy for your business. Put the test secret and Price ID in `.env`. Your customers enter payment details on Stripe, not in Tracefield.
4. Create a Stripe event destination at `https://YOUR-DOMAIN/billing/webhook` and set `STRIPE_WEBHOOK_SECRET` to the corresponding signing secret. Use the events listed below. Test and live keys, prices, and signing secrets are separate.
5. Run `docker compose up -d --build`. Caddy requests a certificate. Visit `/healthz`, `/account`, and `/enroll`. Production cookies require HTTPS. The proxy must forward the public Host header. Custom notebook endpoints are disabled on a shared server.

Subscribe to `checkout.session.completed`, `checkout.session.expired`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `charge.refunded`, `charge.dispute.created` and `charge.dispute.closed`. Checkout currently accepts cards only. Any refund (including partial) or blocking dispute pauses access. Coordinate your published refund policy with this behavior.

## Acceptance before opening sales

From a new browser, open a paid lesson directly: it should lead to enrollment. Register and save the account recovery method. Use Stripe **test checkout**, first canceling and then successfully paying. Verify that only the correct student gains access after the signed payment event, that logging back in restores access, and that a second account remains locked. Exercise refund handling and webhook redelivery in test mode. Attempting to visit a success URL by itself must not enroll anyone.

Monitor container health, disk space, Stripe event delivery failures and application logs. Make sure your support contact and customer-facing purchase terms are published before launch. For live sales set the corresponding live Stripe credentials, live Price and live webhook signing secret, then recreate the course container. Keep test and live deployments on separate data volumes.

## Backups and recovery

Use SQLite's online backup API rather than copying a running database file. For example, `docker compose exec course python backup.py /var/lib/tracefield/backups/before-release.db`. The command refuses to overwrite existing snapshots and checks integrity. Copy snapshots to private off-host storage, protect the deployment signing secret separately, and practice restoring to staging. Treat all backups as sensitive: they contain student work and account records. Stop the application before restoring into a fresh data volume. Never use `docker compose down -v` on a volume you intend to keep.

## Local preview

`python app.py` binds to loopback by default. `/account` works without Stripe credentials. Checkout requires the configured Stripe environment variables; the plain Python launcher reads the environment, not `.env`. Existing pilot users must register before accessing paid features. Do not reuse local pilot data for a public production launch without the owners' authorization.
