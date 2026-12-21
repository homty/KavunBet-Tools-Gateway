# KavunBet Tools Gateway

Nginx provides one HTTP endpoint for API traffic. Go Auth owns credentials,
registration policy and tokens. React is hosted separately.

## Gateway roadmap — 11 steps

1. Worker processes
2. Worker connections
3. HTTP settings, logging and rate limits
4. Upstream services, connection reuse, failover and DNS
5. Server configuration
6. Proxy headers and request IDs
7. Authentication routes
8. Health checks
9. Rate limit testing and tuning
10. Logging and security review
11. Docker integration

Steps 5–10 revisit the running configuration to explain and test each part.

## Run locally

Use a user-defined Docker network shared with the Go Auth container.
The default upstream requires a running container named auth-kavunbet-tools-service on that network.
Replace tools-local with your network name.

```sh
docker build -t kavunbet-gateway:local .
docker run --rm --name tools-gateway --network tools-local \
  -p 127.0.0.1:3000:3000 kavunbet-gateway:local
```

For a gateway-only smoke test without Auth or a shared network, use this instead.
The loopback address is inside the gateway container, so Auth requests will fail with 502.

```sh
docker run --rm --name tools-gateway -e AUTH_UPSTREAM=127.0.0.1:3001 \
  -p 127.0.0.1:3000:3000 kavunbet-gateway:local
```

In another terminal run

```sh
docker exec tools-gateway nginx -t
curl -i http://127.0.0.1:3000/health
curl -i http://127.0.0.1:3000/api/v1/auth/me
curl -i http://127.0.0.1:3000/
```

Expect 200, 401 with a reachable Auth service and no token, then 404.

## How requests flow

Edit nginx.conf in the repository root and rebuild the image. At startup the
image substitutes AUTH_UPSTREAM and DNS_RESOLVER in /etc/nginx/nginx.conf.
Set AUTH_UPSTREAM to a trusted host:port without a scheme or slash.
Nginx refreshes upstream addresses at runtime. If no address is available,
Auth requests can return 502 while the local /health route remains available.
Use /health/auth to check the upstream. See Step 4.6 for cloud DNS settings.

- server groups the rules for the port selected by listen.
- location = /health matches exactly. return sends a response directly.
  A 200 confirms Nginx is serving requests. It says nothing about database health.
- location /api/v1/auth/ selects paths starting with that prefix.
  proxy_pass forwards the method, request body, Authorization header and full
  request path including the query string. Adding a slash after the upstream
  would replace the matched prefix with a slash and break Go routing.
- location / is the least specific prefix. Unmatched paths get a 404.

## Deployment boundary

This first version uses plain HTTP on both legs. Keep it local until TLS and
trusted ingress are configured. AWS and Azure Terraform configurations should
provide the upstream address and route traffic to port 3000. For a separate
browser origin, plan CORS or route /api through the frontend origin.

GET /health/auth proxies to Auth /health. POST /api/v1/auth/login is public.
GET /api/v1/auth/me and POST /api/v1/auth/register require a Bearer token.
Go enforces registration permissions using the caller's current account.
The upstream block names the Auth destination. proxy_set_header forwards
the host, peer address, forwarding chain and scheme for diagnostics.
These headers never grant permissions.

## Step 1 — Worker processes

Add this directive at the top of `nginx.conf`, before the `events` block.

```nginx
worker_processes auto;
```

### How it works

Nginx uses a master-worker architecture. This example shows three workers.

```text
          Master process
                │
       ┌────────┼────────┐
       ▼        ▼        ▼
    Worker 1 Worker 2 Worker 3
```

- The **master process** reads the configuration and manages the workers.
- **Worker processes** handle connections and HTTP requests. Each worker uses
  an event loop to handle many connections at once.

With `auto`, Nginx chooses the worker count based on the CPUs it detects.
The diagram is an example. Your machine may run a different number of workers.

### Configuration so far

```nginx
worker_processes auto;

events {
}
```

Keep your existing `http` block below this section.

## Step 2 — Worker connections

Set the connection limit inside the `events` block.

```nginx
events {
    worker_connections 1024;
}
```

### How it works

Each worker can maintain up to 1024 simultaneous connections. Both sides
of a proxied request count toward this limit.

```text
Browser ──────────► Nginx ──────────► Go Auth
        connection 1      connection 2
```

Four workers would have a combined ceiling of 4096 connections. The number
of users the gateway can serve depends on how connections are shared,
how many remain idle and the operating system's file descriptor limits.

### Configuration so far

```nginx
worker_processes auto;

events {
    worker_connections 1024;
}
```

Keep your existing `http` block below this section.

## Step 3 — HTTP configuration

### Step 3.1 — Client keep-alive

Place this directive inside `http`, above the upstream block.

```nginx
http {
    keepalive_timeout 30s;

    # Existing upstream and server blocks
}
```

#### How it works

After a response, Nginx waits up to 30 seconds for another request on
the same idle client connection. The browser can reuse it for a profile
request after login, saving the time needed to open a new connection.

Idle connections count toward the worker connection limit. We chose
30 seconds as a starting point. Upstream connections have separate settings.

### Step 3.2 — Client request timeouts

Place these directives inside `http`, after `keepalive_timeout`.

```nginx
client_body_timeout 15s;
client_header_timeout 10s;
```

#### How it works

- `client_header_timeout` gives the client 10 seconds to send the complete request header.
- `client_body_timeout` allows up to 15 seconds between successive reads of the request body.

For example, an upload can take 40 seconds if Nginx keeps receiving data
every few seconds. A 15-second stall while Nginx waits for the next chunk
can trigger HTTP 408 (Request Timeout). These settings help release stalled
connections and leave room for other requests.

### Step 3.3 — Maximum request body size

Place this directive inside `http`, after the client timeouts.

```nginx
client_max_body_size 1m;
```

#### How it works

Nginx rejects request bodies larger than 1 MiB (1,048,576 bytes) with
HTTP 413 (Content Too Large). This matches the Go Auth request limit.

A login request with a 2 KiB JSON body fits within the limit. A 5 MiB
upload exceeds it. If a future CSV upload route needs more space, set
a higher limit inside that route's `location` block so the Auth limit
stays unchanged.

### Step 3.4 — Send timeout

Place this directive alongside the other timeouts inside `http`.

```nginx
send_timeout 30s;
```

#### How it works

Nginx closes the client connection if it cannot make progress writing the
response for 30 seconds. The timer applies between successive writes.

A CSV download can take several minutes as long as data keeps flowing.
If the client stops reading and the send buffer fills, the timeout limits
how long the gateway holds the stalled connection open.

### Step 3.5 — Server tokens

Place this directive inside `http` to apply it to all gateway routes.

```nginx
server_tokens off;
```

#### How it works

Nginx omits its version from the HTTP Server header and its built-in
error pages. For example, `Server: nginx/1.28.0` becomes `Server: nginx`.
The software name remains visible.

To check the header on the running gateway, use a route that Nginx
answers directly.

```sh
curl -I http://localhost:3000/health
```

### Step 3.6 — Logging

Place both directives inside `http`.

```nginx
access_log /dev/stdout;
error_log /dev/stderr warn;
```

#### How it works

The access log records requests and their HTTP status codes. The error log
records warnings and more severe events, such as a failed connection to Auth.
Sending them to standard output and standard error lets Docker collect both.

```sh
docker logs -f tools-gateway
```

### Step 3.7 — Structured JSON logging

Define the format inside `http` before using it in `access_log`.

```nginx
log_format gateway escape=json
    '{"time":"$time_iso8601","request_id":"$request_id",'
    '"method":"$request_method","path":"$uri",'
    '"status":$status,"request_time":$request_time,'
    '"upstream_time":"$upstream_response_time"}';
access_log /dev/stdout gateway;
```

#### How it works

Each request produces one JSON line. The gateway format uses `escape=json`
to escape variable values. The normalized path in `$uri` excludes the query
string. The format also omits request bodies and authorization headers.

Use `request_id` to find a specific request. Compare `request_time` with
`upstream_time` to see how much of the total duration was spent waiting for
the upstream response. Both use seconds. The upstream field is a string
because it can be empty for local responses or contain several timings
when Nginx retries a request.

### Step 3.8 — Request ID propagation

Place these directives inside the gateway server block.

```nginx
proxy_set_header X-Request-ID $request_id;
add_header X-Request-ID $request_id always;
```

The first directive sends the gateway-generated ID to Go Auth. The second
returns the same ID to the client, including on error responses. Search the
gateway JSON log for the matching request_id. To include that ID in Go logs,
enable Chi's RequestID middleware before its Logger middleware.

### Step 3.9 — Login rate limiting

Define the shared zone inside `http`, outside `server`.

```nginx
limit_req_zone $binary_remote_addr zone=login:1m rate=10r/m;
```

Inside `server`, use an exact match for the login endpoint.

```nginx
location = /api/v1/auth/login {
    limit_req zone=login burst=4 nodelay;
    limit_req_status 429;
    client_max_body_size 4k;
    proxy_pass http://auth-service;
}
```

The workers share 1 MiB of state per Nginx instance. Each client IP
can send five requests immediately from idle. One slot recovers roughly
every six seconds. Excess requests receive HTTP 429. An exact location
takes precedence over the Auth prefix, so it needs its own proxy_pass.

### Step 3.10 — General Auth API rate limiting

Define a second zone inside `http` and apply it to the Auth prefix inside
`server`. Keep the exact login route from Step 3.9.

```nginx
# Inside http
limit_req_zone $binary_remote_addr zone=auth_api:1m rate=5r/s;

# Inside server
location /api/v1/auth/ {
    limit_req zone=auth_api burst=10 nodelay;
    limit_req_status 429;
    client_max_body_size 4k;
    proxy_pass http://auth-service;
}
```

| Path | Sustained rate per IP | Immediate requests from idle |
| --- | --- | --- |
| /api/v1/auth/login | 10 per minute | 5 |
| /api/v1/auth/me and /api/v1/auth/register combined | 5 per second | 11 |
| /health and /health/auth | No rate limit | No rate limit |

The exact login route uses its own zone. Registration goes through the
prefix route so Go Auth can check permissions. Excess requests return 429.
Auth request bodies over 4 KiB return 413. The global default is 1 MiB.

Each gateway instance keeps its own counters. Before running behind cloud
ingress, configure trusted proxy addresses so clients do not all share
the load balancer's IP allowance.

## Step 4 — Upstream services

### Step 4.1 — Naming the Auth service

The `upstream` block gives the Go service the name `auth-service`.
Docker substitutes the value of `AUTH_UPSTREAM` when the gateway starts.
Every `proxy_pass` that references this group uses the configured address.

### Step 4.2 — Reusing upstream connections

```nginx
upstream auth-service {
    server ${AUTH_UPSTREAM};
    keepalive 16;
}
```

Each worker can keep up to 16 idle connections to Auth ready for reuse.
With four workers, that gives a cache of up to 64 idle connections.
Workers can open more connections to handle active requests.

The earlier `keepalive_timeout 30s` controls how long a browser connection
can remain idle. Here, `keepalive 16` controls the size of the upstream cache.

### Step 4.3 — HTTP connection reuse

Place both directives in the gateway `server` block so all Auth routes
inherit them.

```nginx
proxy_http_version 1.1;
proxy_set_header Connection "";
```

Nginx uses HTTP/1.1 for requests to Auth. The empty value omits the
Connection header on that hop. Even when the browser closes its own
connection, the worker can return the Auth connection to the idle pool
and reuse it for another request.

In a local test with one Nginx worker and a mock HTTP/1.1 backend,
three separate client connections shared one upstream TCP connection.

### Step 4.4 — Upstream timeouts

The gateway sets these values in the `server` block. All current proxied
routes use Go Auth, including `/health/auth`. The local `/health` route
answers directly.

```nginx
proxy_connect_timeout 3s;
proxy_send_timeout 10s;
proxy_read_timeout 10s;
```

| Directive | What Nginx waits for |
| --- | --- |
| proxy_connect_timeout | Establishing a new connection to Auth |
| proxy_send_timeout | Progress between successive writes of the request to Auth |
| proxy_read_timeout | The first response data from Auth or more data between reads |

These are starting values for small Auth requests. The read and write timers
measure inactivity. A response can last longer than 10 seconds if data keeps
arriving. If Auth sends no response headers for 10 seconds, the gateway
returns HTTP 504. A timeout does not guarantee that Auth stopped processing
the request. Check whether an account was created before retrying registration.

Future upstreams inherit these settings unless their location overrides them.

### Step 4.5 — Passive failure handling

Nginx observes live requests to decide when to skip a failing Auth address.
The following settings are in the gateway server block.

```nginx
proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;
proxy_next_upstream_tries 2;
proxy_next_upstream_timeout 5s;
```

- A connection error, timeout, invalid response header or listed gateway
  error can trigger a retry before any response reaches the client.
- Two tries include the original request. A second attempt needs another
  available peer. The five-second window limits when a retry can start.
  It does not cancel a running attempt. A full ten-second read timeout
  therefore leaves no time for another attempt.
- Nginx does not replay a POST already sent to Auth. Keep
  `non_idempotent` disabled to avoid duplicate registrations.
  A connection failure before sending the request can still use another peer.
- With multiple peers, two qualifying failures within ten seconds take
  that address out of rotation for ten seconds. Afterward, normal traffic
  can try the address again. A single peer has no failover target.

### Step 4.6 — Load balancing and service discovery

```nginx
upstream auth-service {
    zone auth_peers 64k;
    resolver ${DNS_RESOLVER} valid=10s;
    resolver_timeout 3s;
    server ${AUTH_UPSTREAM} resolve max_fails=2 fail_timeout=10s;
    keepalive 16;
}
```

- `zone` shares addresses and peer health across workers in one gateway.
- `resolve` tracks changes to the Auth hostname without a reload. This
  requires open-source Nginx 1.27.3 or newer. A literal IP stays fixed.
- `valid=10s` sets the DNS cache lifetime. `resolver_timeout` allows three
  seconds for name resolution.
- Nginx uses round robin across the available addresses. If DNS returns
  only a load balancer address, that load balancer selects the replica.

On a user-defined Docker network, the Dockerfile defaults to the embedded
resolver at 127.0.0.11. For AWS or Azure, supply DNS_RESOLVER as a trusted
resolver IP reachable from the gateway and AUTH_UPSTREAM as the internal
Auth hostname and port through Terraform. Changing the environment variables
requires restarting the container. Address changes behind the same hostname
are discovered while running.

[NGINX upstream module](https://nginx.org/en/docs/http/ngx_http_upstream_module.html)
and [proxy retry settings](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_next_upstream)
describe the directives in detail.
