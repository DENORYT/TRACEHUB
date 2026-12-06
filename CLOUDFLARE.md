# Git-connected Pages deployment

Connect the private **DENORYT/TRACEHUB** repository to Cloudflare Pages and authorize that repository in the Cloudflare GitHub App. Production branch: `main`. Use no framework preset, repository root, build command `python tools/build_pages.py` and output directory `pages-dist`. The build needs only Python's standard library. Set `SKIP_DEPENDENCY_INSTALL=1` in Pages. Git integration runs the budget check before every production or preview deployment.

The Pages output contains the public catalog and lesson preview. Run the authenticated Python course service with persistent SQLite storage using **DEPLOY.md**. Set `COURSE_ORIGIN` in Pages to the HTTPS origin of that service (for example `https://learn.example.org`), then rebuild. Account cookies and Stripe traffic stay on that origin. No Stripe or session secrets belong in Pages. Without an origin, the catalog links to the free preview.

The builder rejects more than 19,000 output files or any asset over 24 MiB, below the Free plan limits of 20,000 files and 25 MiB each. Only explicit public assets are copied. To verify locally run the same build command. Monthly builds, concurrency and runtime usage are account-wide quotas: monitor those in Cloudflare and restrict preview branches if needed. See https://developers.cloudflare.com/pages/platform/limits/.
