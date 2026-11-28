# Load Balancer Lab

A Laravel 13 + Vue 3 high-availability lab that demonstrates **load balancing, MySQL primary/replica routing, Redis high availability, rolling deployments, rollback, monitoring, backups, and recovery**.

This README is written for both:

- **Beginners** who want to understand what is going on.
- **Developers / DevOps learners** who want a practical reference project.

---

## What this project is

This project is a **hands-on infrastructure lab** built around a Laravel application.

It is designed to answer questions like:

- How do multiple application servers work together?
- How do you reduce **single points of failure**?
- Why does MySQL usually have **one writer** and multiple **read replicas**?
- How do shared Redis sessions let any application server handle the next request?
- How do you deploy safely without taking the whole site down?
- How do you prove that backups and restore actually work?

---

## Stack

- **Laravel 13**
- **PHP 8.5**
- **Vue 3**
- **MySQL 8.4**
- **Redis HA + Sentinel**
- **HAProxy**
- **Nginx**
- **Docker Compose**
- **GitHub Actions**
- **GHCR (GitHub Container Registry)**
- **Self-hosted GitHub Actions runner**
- **Systemd timers/services**
- **WSL2 / Linux**

---

## Big picture

The platform is built from several layers:

1. One entry gateway forwards traffic to **two HAProxy load balancers**.
2. Traffic is sent to **four Nginx + PHP application pairs**.
3. The application writes to **one MySQL primary** and reads from **three MySQL replicas**.
4. The application uses **Redis HA** for shared cache and shared sessions.
5. CI/CD builds immutable images, publishes them, then performs a **rolling deployment**.
6. A monitoring dashboard shows the health of the infrastructure.
7. Automated backup and restore tests reduce recovery risk.

---

## Architecture overview

![Architecture overview](docs/images/01-architecture-overview.png)

### Beginner explanation

Think of the platform like a factory line:

- **Users** arrive at the front door.
- **Load balancers** decide where to send them.
- **Application servers** do the work.
- **MySQL** stores the durable data.
- **Redis** stores fast shared state such as sessions and cache.
- **GitHub Actions** builds and deploys the application safely.
- **Monitoring and backups** help you detect problems and recover.

---

## How the design reduces single points of failure

![Single point of failure prevention](docs/images/02-single-point-of-failure-prevention.png)

### What is a single point of failure?

A **single point of failure (SPOF)** is one component that can bring down the whole service if it fails.

Examples:

- Only **one load balancer**
- Only **one app server**
- Only **one session store**
- Only **one copy of important data**
- Backups that exist but are never tested

### How this lab reduces SPOFs

- **2 load balancers** instead of 1
- **4 app servers** instead of 1
- **1 MySQL writer + 3 replicas** instead of only 1 database node
- **Redis HA + Sentinel** instead of isolated local sessions
- **Rolling deployments** instead of a full stop / full restart deployment
- **Backup + restore testing** instead of blind trust

> Important: all containers run on one host. The gateway, MySQL router and Redis router remain single points of failure. MySQL crash promotion is not automatic. The router fails closed when any database is unreachable. This is a lab, not a production HA guarantee.

---

## MySQL read / write routing explained

![MySQL read write routing](docs/images/03-mysql-read-write-routing.png)

### The simple rule

- **Writes** go to **MySQL 01 (Primary)**.
- **Reads** can go to **MySQL 02, 03, and 04 (Replicas)**.

### Why only one writer?

Having **one writer** keeps data changes controlled and predictable.

That matters because:

- It reduces conflicting writes.
- It makes replication easier to reason about.
- It keeps failover safer.
- It makes debugging far easier.

### Typical write examples

These should go to the writer:

- `INSERT`
- `UPDATE`
- `DELETE`
- migrations
- queue writes
- job state updates
- user/account changes

### Typical read examples

These can often go to replicas:

- `SELECT` queries
- dashboards
- listings
- reports
- non-critical read-only pages

### Why use replicas?

Replicas help by:

- spreading read traffic
- reducing pressure on the primary
- improving resilience
- giving more options during maintenance or failure

### Important note

Replicas are **not** a substitute for backups.

If bad data is replicated, it can spread to the replicas too. That is why backups still matter.

---

## Redis high availability for cache and sessions

![Redis high availability](docs/images/04-redis-high-availability.png)

### What Redis is doing here

Redis is used for fast shared state, especially:

- **sessions**
- **cache**
- optionally **locks / queues**

### Why shared sessions matter

If each PHP server kept sessions locally:

- a user might log in on one server,
- then the next request might hit another server,
- and that second server would not know the user session.

That causes broken behaviour unless you use sticky sessions or shared state.

With **shared Redis sessions**:

- any app server can serve the next request
- users remain logged in across the cluster
- you do not depend on one specific app server

### What Sentinel does

Sentinel watches the Redis nodes.

If the Redis primary fails:

1. Sentinels detect the problem.
2. They agree on a failover decision.
3. A replica is promoted to primary.
4. The router / clients follow the new primary.

This is how Redis becomes more resilient than a single standalone node.

---

## CI/CD, release, deployment and rollback

![CI CD release deployment and rollback](docs/images/05-cicd-release-deployment-rollback.png)

### Release flow

1. Developer pushes code to GitHub.
2. **tests** and **Lab CI** run.
3. A release workflow builds an **immutable release** after CI verification.
4. PHP and Nginx images are published to **GHCR**.
5. The deployment workflow is manually triggered and a **self-hosted runner** deploys the selected release.
6. Deployment happens as a **rolling deployment**.
7. Health checks run after each application pair update.
8. If a step fails, rollback is available.

### What “immutable release” means

An **immutable release image** is a versioned container image that should not be changed after it is built.

This is useful because it gives:

- repeatable deployments
- traceable versions
- easier rollback
- less “works on one server but not another” behaviour

### What “rolling deployment” means

Instead of taking all app servers down at once, you update them **one pair at a time**.

That means:

- some capacity stays available during deployment
- problems are found earlier
- the blast radius is reduced
- recovery is faster if something goes wrong

### What rollback means

Rollback means returning to the **previous known good release**.

That is important because a deployment strategy is only truly safe if recovery is also fast.

---

## Monitoring, backups and recovery

![Monitoring backups and recovery](docs/images/06-monitoring-backups-recovery.png)

### Monitoring dashboard

The Vue dashboard shows a live view of the infrastructure, including things like:

- running containers
- current MySQL primary
- Redis cluster state
- gateway response time
- latest backup timestamp
- application health

### Backups

A typical backup flow in this project is:

1. run `mysqldump`
2. compress the backup
3. generate **SHA256 checksums**
4. store the files safely

### Restore testing

A backup is not enough by itself.

You only gain real confidence when you:

- validate the files
- restore into a test environment
- verify the tables/data
- confirm the result succeeded

### Important principle

> A backup is only trustworthy when you also test restore.

---

## Current platform layout

### Entry layer

- `lab-haproxy-01`
- `lab-haproxy-02`

### Application layer

- `lab-nginx-01` + `lab-php-01`
- `lab-nginx-02` + `lab-php-02`
- `lab-nginx-03` + `lab-php-03`
- `lab-nginx-04` + `lab-php-04`

### Database layer

- `lab-mysql-01` → **Primary / writer**
- `lab-mysql-02` → **Replica / read-only**
- `lab-mysql-03` → **Replica / read-only**
- `lab-mysql-04` → **Replica / read-only**
- `lab-mysql-router`
- `lab-mysql-health`

### Redis layer

- `lab-redis`
- `lab-redis-02`
- `lab-redis-03`
- `lab-sentinel-01`
- `lab-sentinel-02`
- `lab-sentinel-03`
- `lab-redis-router`

### Supporting services

- `lab-gateway`
- self-hosted GitHub Actions runner
- monitoring service / timers
- backup service / timers
- restore test service / timers

---

## Verified outcomes in this lab

The build and acceptance work demonstrated:

- MySQL primary/replica routing working
- single writer verification passing
- replication health verification passing
- Redis high-availability routing working
- rolling deployments working across all four application server pairs
- rollback testing working
- backup integrity checks working
- restore testing working
- monitoring dashboard working
- protected infrastructure endpoints working
- CI workflows and release workflows passing

---

## Why this project is useful for beginners

This lab teaches several important real-world ideas at once:

### 1. Availability is a system design problem

It is not enough to write working application code. You also need the surrounding system to stay available.

### 2. Scale-out and safety are different ideas

Adding more servers can help performance, but you still need safe deployment, recovery, and monitoring.

### 3. “Read” and “write” are not the same

Many learners first think of a database as a single box. This lab shows why real systems often separate:

- **write path** → controlled and consistent
- **read path** → distributed and scalable

### 4. Shared state matters

Sessions, cache, locks, and queues change how multiple app servers behave together.

### 5. Backups are only half the story

You also need recovery testing.

---

## Example beginner questions answered by this repo

### Why not write to every MySQL server?

Because multiple independent writers make consistency and conflict management much harder. One writer is simpler and safer for this design.

### Why use read replicas?

To spread read traffic and improve resilience.

### Why use Redis for sessions?

So any application server can handle the next request and the user stays logged in.

### Why have two HAProxy instances?

To reduce the chance that one failed load balancer stops the whole service.

### Why deploy one app pair at a time?

To keep the service available and reduce risk during release.

### Why test rollback?

Because safe delivery means being able to recover quickly, not just deploy quickly.

---

## Suggested future improvements

If you want to keep extending the lab, useful next steps could include:

- adding alerting (email / Slack / Teams)
- adding Prometheus + Grafana metrics
- adding synthetic uptime checks
- documenting failover runbooks
- adding blue/green deployment experiments
- adding database maintenance runbooks
- adding chaos testing / fault injection
- moving secrets to a more formal secret-management approach
- extending load/performance testing

---

## Repository image paths

If you add these files to the repository, the images will live at:

- `docs/images/01-architecture-overview.png`
- `docs/images/02-single-point-of-failure-prevention.png`
- `docs/images/03-mysql-read-write-routing.png`
- `docs/images/04-redis-high-availability.png`
- `docs/images/05-cicd-release-deployment-rollback.png`
- `docs/images/06-monitoring-backups-recovery.png`

---

## Suggested commit message

```bash
git commit -m "Add README and infrastructure architecture diagrams"
```

---

## Final beginner summary

This project shows how to build a Laravel application platform that is **more resilient, easier to operate, safer to deploy, and easier to recover**.

If you remember only five things, remember these:

1. **Avoid unnecessary single points of failure.**
2. **Use one database writer and controlled read replicas.**
3. **Use shared Redis sessions across all app servers.**
4. **Deploy gradually and verify health after each step.**
5. **Test restore, not just backup.**


## Infrastructure Control Centre

The full-width light dashboard uses horizontal navigation. Authorised users are redirected from `/dashboard` to `/infrastructure`; ordinary users keep the normal dashboard. Existing authentication and two-factor settings are unchanged.

**Protected management mode:** at least one load balancer and two other healthy application servers must remain available before stopping or restarting an application server. The main database cannot be stopped or promoted through the dashboard. Read-only databases can be restarted, but this may temporarily interrupt all database traffic because the router fails closed. Redis failover and release deployment/rollback remain host/workflow procedures. Password confirmation is required for management actions. Five-second notifications report submission and observed results; the Activity page retains operation history.

### Dashboard page previews

These are browser-rendered design previews based on the Vue template and representative lab data, **not live screenshots of the running installation**.

#### Overview

![Overview design preview](docs/images/dashboard/01-overview.png)

#### Servers

![Servers design preview](docs/images/dashboard/02-servers.png)

#### Databases

![Databases design preview](docs/images/dashboard/03-databases.png)

#### Cache

![Cache design preview](docs/images/dashboard/04-cache.png)

#### Deployments

![Deployments design preview](docs/images/dashboard/05-deployments.png)

#### Backups

![Backups design preview](docs/images/dashboard/06-backups.png)

#### Activity

![Activity design preview](docs/images/dashboard/07-activity.png)

### Verification and limitations

The original lab passed 24/24 container checks, controlled MySQL switching, TLS verification, isolated restoration and manual rolling release rollback on 28/11/2026. The health endpoint benchmark was 100 requests at concurrency 8: 100 successful, mean 13.7 ms, p95 85.05 ms, 567.47 requests/s; 25 requests per application server. These are health endpoint measurements, not a full workload benchmark. The Control Centre changes require separate live acceptance. Automatic failed-deployment recovery has not been tested. Host configuration is not yet fully reproducible from GitHub. Never commit production Compose secrets, passwords or private keys.
