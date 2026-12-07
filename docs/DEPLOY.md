# Deploying Janus

Production layout:

- **Backend:** one Oracle Cloud Always Free Ampere A1 VM (arm64, 1 OCPU / 6 GB; up to 2 / 12 fits the Always Free allowance) runs `compose.prod.yml`: Caddy (HTTPS), api, worker and Redis.
- **Frontend:** Vercel.
- **Database and auth:** a separate Supabase project, `janus-prod`.
- **Traces:** Langfuse Cloud.

The reasons are in `docs/DECISIONS.md` (section 7, "Hosting", and section 8 for the keepalive load).

Steps marked **(owner)** happen in a web console and can't be scripted. Do them in order.

---

## 1. Oracle Cloud (owner)

### 1.1 Account
1. Go to <https://cloud.oracle.com> and choose **Sign up**.
2. Choose the **home region** carefully:
   - It can't be changed later.
   - Always Free A1 capacity varies by region.
   - Pick the region closest to your Supabase region (Supabase → Project Settings → General).
3. A card is needed for identity verification. On the Always Free tier it isn't charged.

### 1.2 Always Free or Pay As You Go: your choice
Both keep Always Free resources free. They differ in what can go wrong.

| | Stay Always Free | Upgrade to Pay As You Go |
|---|---|---|
| Cost | $0; nothing can be charged | $0 while you stay within Always Free limits; **a paid resource created by mistake is billed** |
| Idle reclaim | Oracle may reclaim idle Always Free instances: over 7 days, p95 CPU, network and (A1) memory all under 20%. A quiet demo can hit this. | Oracle's page doesn't say PAYG is exempt, so treat it as a risk either way. |
| A1 capacity | "Out of host capacity" is common in busy regions | Commonly reported to help; Oracle's out-of-capacity note suggests upgrading, but doesn't promise capacity |
| Upgrade | (none) | Oracle authorizes **$100** on the card and reverses it; the bank may show the hold for days |
| Card | Kept on file for verification | Used for billing |

**If you choose PAYG**, do these first, in this order:
1. Billing & Cost Management → **Budgets** → Create Budget: monthly, **$1**, with an alert rule at 100% of actual spend sent to your email.
2. Then Billing → **Upgrade and manage payment** → Pay As You Go.
3. Then add the quota policy (§1.8), which blocks paid compute instead of only emailing about it.

An alert doesn't stop anything, and Oracle's cost data can lag by hours.

This guide first promised that Janus would never generate CPU load to dodge idle reclaim. That changed on 2026-12-07 at the owner's request: the VM runs a small hourly burst at the lowest priority (see "Idle reclaim protection" below). Oracle's page doesn't forbid it, but it works around Oracle's capacity policy, so it's a mitigation and not a guarantee.

### 1.3 SSH key (on your PC)
```bash
ssh-keygen -t ed25519 -f ~/.ssh/janus_oci     # upload ~/.ssh/janus_oci.pub below; keep the private key
```

### 1.4 Network
1. Networking → Virtual Cloud Networks → **Start VCN Wizard**.
2. Choose "Create VCN with Internet Connectivity" and keep the defaults. This creates a public subnet.

### 1.5 Instance
Compute → Instances → **Create instance**:

| Field | Value |
|---|---|
| Name | `janus` |
| Image | **Canonical Ubuntu 24.04** (the aarch64 build is picked automatically for Ampere) |
| Shape | Change shape → Ampere → **VM.Standard.A1.Flex**, **1 OCPU / 6 GB** (or up to 2 / 12). Never A2 or A4: those are paid shapes |
| Networking | the wizard's VCN, its **public subnet**, "Assign a public IPv4 address" = yes |
| SSH keys | upload `janus_oci.pub` |
| Boot volume | default (~47 GB; Always Free covers 200 GB of block storage in total) |

- Create the instance and note its **public IP**.
- Leave the fault domain unset. On "Out of capacity", try the other availability domains, then retry later.
- **Out of capacity everywhere:** `scripts/oci_retry_launch.ps1` (local only, gitignored) retries the same launch through the OCI CLI in every AD every 10 minutes. It never creates a second `janus` and stops at the first success. It reads the tenancy and subnet OCIDs from an untracked `scripts/oci_retry_launch.config.json`, and `-DryRun` tests everything without launching.

### 1.6 Ingress rules
1. Networking → your VCN → the public subnet → **Default Security List** → Add Ingress Rules.
2. Add two rules, both stateful, from source CIDR `0.0.0.0/0`, protocol TCP:
   - destination port **80** (Let's Encrypt HTTP challenge and the redirect to HTTPS)
   - destination port **443**
3. Port 22 is already open. Optionally restrict it to your own IP.

### 1.7 Hostname (DuckDNS)
1. Sign in at <https://www.duckdns.org>.
2. Create a subdomain such as `janus-yourname`, so the host is `janus-yourname.duckdns.org`.
3. Set it to the instance's public IP.
4. Keep the **token** private. It goes only into a root-only file on the VM (step 2.2).

### 1.8 Quota policy (Pay As You Go only)
A compartment quota blocks every compute shape except Always Free A1, so a wrong click can't create a paid instance. Create it with the OCI CLI (or Governance → Quotas → Create quota):

```
zero compute-core quotas in tenancy
set compute-core quota standard-a1-core-count to 2 in tenancy where request.ad = <your AD>
zero compute-memory quotas in tenancy
set compute-memory quota standard-a1-memory-count to 12 in tenancy where request.ad = <your AD>
```

- Statements in one policy run in order, and a later `set` overrides an earlier `zero` for the same resource. Keep all four in one policy, in this order.
- A1 quotas count per availability domain, so pin them to the VM's AD. "2 in tenancy" alone would allow 2 in every AD.
- New policies take up to 10 minutes to apply. Check with `oci limits resource-availability get --service-name compute --limit-name standard-a1-core-count --availability-domain <AD>`: the VM's AD shows the free remainder, other ADs and paid shapes (e.g. `standard-e4-core-count`) show 0.
- To undo, delete the quota.

---

## 2. The VM

### 2.1 First login
```bash
ssh -i ~/.ssh/janus_oci ubuntu@<public-ip>
```

### 2.2 Bootstrap (idempotent; safe to re-run)
```bash
sudo git clone https://github.com/<owner>/Janus.git /opt/janus   # private repo: use a read-only deploy key
sudo chown -R ubuntu:ubuntu /opt/janus
sudo DUCKDNS_DOMAIN=janus-yourname bash /opt/janus/scripts/vm_bootstrap.sh
# The script asks for the DuckDNS token on stdin and stores it in /root/duckdns.token (mode 600).
```

What the script does:
- **OS updates:** `apt full-upgrade`, then `unattended-upgrades` for security updates with an automatic reboot at 04:00 UTC.
- **Hardening:** UTC timezone, `fail2ban` for sshd, and SSH password login asserted off.
- **Firewall:** opens 80/443 in the image's iptables rules. OCI's Ubuntu images reject everything except 22 by default. The rules are saved with `netfilter-persistent`.
- **Docker:** Engine and the compose plugin from Docker's apt repository, enabled at boot. Logs rotate at 10 MB × 3.
- **Swap:** a 2 GB swapfile.
- **DuckDNS:** a cron job that updates the IP every 5 minutes.

Only Caddy publishes ports (80/443). Docker-published ports bypass host firewall rules, so `api` and `redis` publish nothing.

### 2.3 Secrets
1. Create `/opt/janus/.env.prod` from `.env.prod.example`, either on the VM or by `scp` from your PC.
2. Run `chmod 600 /opt/janus/.env.prod`.

The file is gitignored and never enters an image. It holds:
- the prod Supabase database URL and keys
- the LLM provider keys
- the Langfuse keys
- a new random `IP_HASH_SALT` (`openssl rand -hex 32`)
- `CORS_ALLOWED_ORIGINS` (the Vercel URL)
- `JANUS_HOST` (the DuckDNS host)
- `APP_ENV=production`, which makes the api and worker refuse to start with dev-only settings

### 2.4 Deploy and roll back
```bash
cd /opt/janus && bash scripts/deploy.sh            # origin/main
bash scripts/deploy.sh <git-sha>                   # deploy (or roll back to) a specific commit
```
`deploy.sh`:
1. checks out the ref
2. builds the arm64 image on the VM
3. runs `docker compose -f compose.prod.yml --env-file .env.prod up -d`
4. waits for `https://$JANUS_HOST/healthz` to report `db` and `redis` as `ok`
5. prunes old images

Containers use `restart: unless-stopped`, and Docker starts at boot, so the stack comes back by itself after a reboot.

### 2.5 Migrations
Migrations are a manual step that runs before a deploy that needs them. Run it from your PC (Git Bash), with the filled-in `.env.prod` in the repo root (untracked):
```bash
bash scripts/migrate_prod.sh            # or: bash scripts/migrate_prod.sh path/to/env-file
```
- It reads `DATABASE_URL` and `SUPABASE_URL` only from that file.
- It refuses unless the database user's project ref (`postgres.<ref>`) matches `SUPABASE_URL`, and refuses your dev project's ref (from `.env`) or a non-5432 port.
- The URL reaches the `postgres:17` container through a temporary 600 file, never the command line.
- Each migration runs once, in its own transaction, so re-running is safe.

---

## 3. Supabase prod project (owner)
1. Create a new project, `janus-prod`, in the same region as the VM. The free plan allows 2 active projects, and dev uses the other one.
2. Storage: create a **private** bucket named `evidence`.
3. Apply the migrations (step 2.5).
4. Authentication → **URL Configuration**:
   - Site URL: `https://<project>.vercel.app`
   - Redirect URLs: add `https://<project>.vercel.app/auth/callback`
5. Authentication → **Providers → GitHub**: enable it and paste the Client ID and Secret from step 5.
6. Copy into `.env.prod`:
   - `SUPABASE_URL`
   - `SUPABASE_SECRET_KEY`
   - the session-pooler `DATABASE_URL` (Connect → Session pooler, port 5432)

   Copy into Vercel (step 4):
   - the URL
   - the anon/publishable key

**Inactivity pause:** free projects pause after about one week of low database activity.
- The `keepalive` GitHub Actions workflow calls `https://<host>/healthz` once a day. `/healthz` reads a row from the `scans` table, so each call is real database activity.
- If the workflow emails you a failure, check the VM (`docker compose ps`) and the Supabase dashboard.
- It needs the repo variable `JANUS_HOST` (Settings → Secrets and variables → Actions → Variables). Until that is set, the workflow does nothing.

---

## 4. Vercel (owner)
1. Add New → Project → import the GitHub repository.
   - **Root Directory: `apps/web`**
   - Framework: Next.js
   - Node.js version: 24.x (Settings → Build and Deployment)
   - Leave "Include files outside the root directory in the Build Step" **on**. `/how-it-works` imports `evals/results/latest.json` at build time.
2. Environment Variables (Production):

| Name | Value |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | prod project URL |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | prod anon / publishable key (never the secret key; the build refuses it) |
| `NEXT_PUBLIC_API_URL` | `https://<host>.duckdns.org` |
| `API_INTERNAL_URL` | `https://<host>.duckdns.org` (Vercel functions reach the API over the public URL) |
| `NEXT_TELEMETRY_DISABLED` | `1` |

3. Deploy, and note the production URL `https://<project>.vercel.app`.
4. Put that URL in `CORS_ALLOWED_ORIGINS` in `.env.prod` and run `deploy.sh` again.

---

## 5. GitHub OAuth app for prod (owner)
An OAuth app has a single callback URL, so prod gets its own app. The dev app stays unchanged.

1. GitHub → Settings → Developer settings → OAuth Apps → **New OAuth App**:
   - Application name: `Janus (prod)`
   - Homepage URL: `https://<project>.vercel.app`
   - Authorization callback URL: `https://<prod-ref>.supabase.co/auth/v1/callback`
2. Generate a client secret.
3. Paste the Client ID and secret into Supabase (step 3.5).

---

## 6. Langfuse (owner)
1. Create a Langfuse Cloud account and a project.
2. In Project Settings → API Keys, create a key pair.
3. Set these in both `.env` (local) and `.env.prod`:
   - `LANGFUSE_PUBLIC_KEY`
   - `LANGFUSE_SECRET_KEY`
   - `LANGFUSE_HOST`: the region URL shown in the project settings, e.g. `https://cloud.langfuse.com`

Tracing is off whenever any of the three is missing.

---

## 7. Checks after a deploy
```bash
bash scripts/prod_smoke.sh <host>.duckdns.org https://<project>.vercel.app              # free
bash scripts/prod_smoke.sh <host>.duckdns.org https://<project>.vercel.app --rate-limit # starts 3 scans
```
The script checks:
- `/healthz`
- that SSRF targets on the VM's network are rejected (422)
- that HTTP redirects to HTTPS, and that errors carry no stack traces
- with `--rate-limit` only: that a spoofed `X-Forwarded-For` doesn't bypass the anonymous rate limit
- that an unknown origin gets no CORS headers

Then do the phone walkthrough from SPEC §13 Day 6.

## 8. Operations
| Task | How |
|---|---|
| Logs | `docker compose -f compose.prod.yml logs -f api worker` |
| Memory | `docker stats` (the worker peaks during Chromium page loads) |
| OS updates | automatic (security updates; reboot at 04:00 UTC when a kernel update needs one) |
| Example scans | `docker compose -f compose.prod.yml --env-file .env.prod run --rm worker python -m janus.cli scan <url> --pages 3 --example` |
| Backend down | the landing page keeps showing the last examples (Vercel ISR); scans and share links return `unavailable` until it is back |
| Idle reclaim timer | `systemctl list-timers janus-keepalive-load.timer`; logs: `journalctl -u janus-keepalive-load -n 5 --no-pager` (see below) |

### Supabase usage (prod project)
Snapshot read by the owner from the dashboard on **2026-12-07**, after the three example scans and the phone walkthrough:

| Measure | Usage |
|---|---|
| Database size | 0.029 GB |
| Storage size | 0 GB |
| Egress | 0.001 GB |
| Monthly active users | 1 |

How to re-check: supabase.com/dashboard → the organization (top-left switcher) → **Usage**, filtered to the `janus-prod` project, current billing period. The plan's limits are shown on the same page; this snapshot records usage only.

## 9. Idle reclaim protection
**What Oracle says** ([Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm), "Reclamation of Idle Compute Instances", read 2026-12-07): "Idle Always Free compute instances may be reclaimed by Oracle." An instance counts as idle if, during a **7-day period**, all of these are true:
- CPU utilization for the 95th percentile is less than 20%
- network utilization is less than 20%
- memory utilization is less than 20% (A1 shapes only)

The page doesn't say whether Oracle stops or terminates, whether Pay As You Go is exempt, or what sample size the percentile uses. It has no advice on avoiding reclaim and no rule against generating load.

**What the timer does.** All three conditions must hold for an instance to be idle, so breaking one is enough. CPU is the one we can move (network can't be raised sensibly, and memory sits right around 20% already, so don't rely on it).
- `janus-keepalive-load.timer` starts `janus-keepalive-load.service` at the top of every hour.
- The service runs one `sha256sum /dev/zero` per CPU for **15 minutes**, then exits. That's 25% of the time, well above the 5% of samples a 95th percentile needs. At per-minute samples p95 is about 100%; if Oracle averages per hour, the mean is about 28%.
- It runs at `nice 19`, the idle scheduling class and CPU weight 1, so the api and worker are never slowed. It reads only `/dev/zero`: no disk, no network (`PrivateNetwork`), no containers. Memory is capped at 64 MB and the run is bounded by `timeout` and the unit's own timeout.
- One line per run goes to the journal, for example `janus-keepalive-load: burned 1 core(s) for up to 900s, exit 0`. It holds no secrets.

**Install** (on the VM; idempotent, no redeploy needed, `vm_bootstrap.sh` does it too):
```bash
cd /opt/janus && git fetch -q origin && git checkout -q --detach origin/main
sudo bash scripts/vm_install_keepalive.sh
```

**Check**
```bash
systemctl list-timers janus-keepalive-load.timer
journalctl -u janus-keepalive-load -n 5 --no-pager
sudo KEEPALIVE_SECONDS=20 /usr/local/bin/janus-keepalive-load     # 20-second test run
```

**Remove** (puts everything back):
```bash
sudo bash scripts/vm_install_keepalive.sh --remove
```

**Verify in the OCI console**
1. Compute → Instances → `janus` → **Metrics** → **CPU utilization**; set the window to 7 days. Expect a spike to about 100% for 15 minutes at the start of every hour.
2. Optional percentile check: Observability & Management → Monitoring → **Metrics Explorer**, namespace `oci_computeagent`, Advanced Mode, query `CpuUtilization[1m].percentile(0.95)`. Treat it as a sanity check; Oracle's own measurement isn't documented.

**Limits.** The burst only runs while the VM and timer are up (the timer is enabled, so it restarts after the 04:00 UTC update reboot). It can't prove how Oracle measures. If an instance is reclaimed anyway, check the charts above and rebuild with the checklist below.

## 10. Rebuild the VM from scratch
Use this after a reclaim or a lost instance. The hostname, Vercel and Supabase settings don't change if the DuckDNS name keeps pointing at the new IP.
1. Create the instance as in §1.5 (same shape, Ubuntu 24.04, `janus_oci.pub`), with the ingress rules from §1.6.
2. Point DuckDNS at the new public IP (§1.7).
3. SSH in, clone the repo to `/opt/janus` and `chown` it (§2.1), then run `sudo DUCKDNS_DOMAIN=<name> bash scripts/vm_bootstrap.sh` (§2.2). It also installs the idle-reclaim timer. Log out and back in.
4. Copy `.env.prod` from your PC: `scp -i ~/.ssh/janus_oci .env.prod ubuntu@<ip>:/opt/janus/.env.prod`, then `chmod 600` it on the VM.
5. `cd /opt/janus && bash scripts/deploy.sh` (builds the arm64 image; about 15 minutes).
6. `bash scripts/prod_smoke.sh <host>.duckdns.org https://<project>.vercel.app` from your PC.
7. Check `systemctl list-timers janus-keepalive-load.timer` on the VM.

Redis starts empty, which is safe: on start the worker marks stale running scans failed and re-enqueues queued ones. Scans, reports and example scans are in Supabase and are untouched. Migrations aren't needed.
