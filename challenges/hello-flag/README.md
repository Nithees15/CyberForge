# hello-flag — a worked example of building a challenge image

A complete, working CTF challenge in about forty lines. Read the
[Dockerfile](Dockerfile) and [app/server.py](app/server.py) — both are commented
line by line, and between them they cover everything you need to build your own.

---

## The three words

**Image** — a frozen filesystem plus a note saying which command to run. Think of
it as a `.zip` of a whole tiny Linux system, with a default program. It does not
run. It has no memory, no processes, no IP address. It is a *template*.

**Container** — one running instance of an image. Start three containers from one
image and you have three isolated processes that all began from identical
filesystems and then diverged. Stop one and its changes are gone, unless they
were written to a volume.

**Service** — CyberForge's word. A service is *"run a container from this image,
with this network, these ports, these limits"*. The Services list on your lab
page is a list of container recipes. Editing a service changes the recipe; the
change takes effect the next time the lab starts.

The relationship: **Dockerfile → (build) → image → (run) → container**, and a
CyberForge service is what decides *how* to run it.

---

## Where images come from

Two ways, and only two.

**Someone else built it.** `busybox:1.37`, `python:3.12-alpine`,
`nginx:1.27-alpine` are on Docker Hub. Naming one is enough — Docker downloads it
the first time. This is what your starter lab does today.

**You built it.** That is what this directory is for.

The name has three parts: `hello-flag:1` is `repository:tag`. The tag is a label,
not a version number that Docker understands — `1`, `v2`, `2026-08-04` are all
fine. Two rules worth keeping:

- **Never use `latest` for a challenge.** It means "whatever I last built", which
  makes a lab that worked yesterday and fails today impossible to explain.
- **Change the tag when you change the challenge.** `hello-flag:1` → `:2`. A
  container already running `:1` keeps running `:1`; that is a feature.

---

## Building it

From this directory:

```bash
docker build -t hello-flag:1 .
```

Three parts:

- `docker build` — read a `Dockerfile` and produce an image.
- `-t hello-flag:1` — tag (name) the result.
- `.` — the **build context**: the directory sent to the builder. `COPY` can only
  see files inside it. `COPY ../secret .` fails by design.

The image now lives in your local Docker. `docker images` lists it. It has not
been uploaded anywhere, and it does not need to be — CyberForge checks locally
before trying to pull, so a locally-built image works immediately.

### Rebuilding

Editing `app/server.py` does **not** change an image you already built. The image
is a snapshot. Run `docker build` again.

Docker caches each instruction. Change only `server.py` and the `FROM`, `WORKDIR`
steps are reused — the rebuild takes under a second. This is why `COPY` of your
source usually comes *after* installing dependencies: it keeps the expensive step
cached.

---

## Running it directly

Before wiring anything into CyberForge, check it works on its own:

```bash
docker run -d --name hf --cap-drop ALL -p 18090:8080 \
  -e CTF_FLAG="CYBERFORGE{your_flag_here}" hello-flag:1
```

- `-d` — background.
- `--cap-drop ALL` — **match what CyberForge does.** If it fails here, it will
  fail there, and debugging is far easier at this level.
- `-p 18090:8080` — publish container port 8080 as host port 18090. Left is the
  host, right is the container.
- `-e` — set an environment variable.

Then:

```bash
curl http://localhost:18090/                              # the landing page
curl http://localhost:18090/flag                          # 403
curl -H "X-Client: admin-console" http://localhost:18090/flag   # the flag
```

Clean up: `docker rm -f hf`.

When something does not work:

```bash
docker logs hf          # what the program printed — start here, always
docker ps -a            # did it exit? what code?
docker exec -it hf sh   # a shell inside a *running* container
```

---

## Wiring it into a lab

On the lab page:

1. **Stop the lab.** A running lab is read-only, so its definition cannot drift
   from the containers actually running.
2. **Edit** the `challenge` service.
3. Set **image** to `hello-flag:1`.
4. Set the port mapping to container `8080` → host `18080` (any free host port
   ≥ 1024).
5. Add the environment variable `CTF_FLAG` with your flag.
6. Under **Networking**, the network the service is on must be **routed**
   (`internal: false`) for a host port to work. If it is isolated, starting is
   refused with an explanation — that refusal is deliberate, see below.
7. **Start.**

---

## Swapping the image? Clear the command

A service's **command** field overrides the image's `CMD`. That is useful — it is
how the starter template makes a bare `busybox` serve a page without building
anything — but it is sticky.

Change the image and leave the old command in place and you get the previous
image's command running inside the new image. The first time this happened here,
busybox's `mkdir -p /www && httpd ...` ran inside `hello-flag:1`, whose `CMD` is
`python server.py` and which runs as the non-root `ctf` user:

```
mkdir: can't create directory '/www': Permission denied
```

The container crash-looped, the lab reported `running`, and the port answered
nothing. Nothing was wrong with the image — it was being told to run the wrong
program.

**When you point a service at your own image, clear the command field** unless
you specifically intend to override `CMD`. Your Dockerfile already says what to
run.

---

## Four things that will bite you

**Capabilities.** Services run with `cap_drop: ALL`. Most programs do not care.
Some do: stock `nginx` chowns its cache directory at startup and needs
`CAP_CHOWN`, so it crash-loops without it. Add the specific capability the
program needs on the service, rather than reaching for `privileged`. Test with
`--cap-drop ALL` locally and you will never be surprised.

**Bind to `0.0.0.0`, not `127.0.0.1`.** Inside a container, loopback means *that
container only*. A server bound to `127.0.0.1` starts perfectly and is reachable
from nowhere — not from a published port, not from another container. This is the
most common cause of "it says running but nothing answers".

**Ports below 1024 need `CAP_NET_BIND_SERVICE`.** Listen on 8080, not 80. The
host side is free to be anything ≥ 1024.

**Isolated networks silently drop published ports.** Docker accepts a port
mapping on an `internal` network and then never routes it — the container starts,
the lab says `running`, and the port does nothing. CyberForge refuses to start
that combination instead, and tells you which network to change. Isolated is the
default because a security lab should fail closed.

---

## Two ways to reach a challenge

**From the host** — publish a port, mark the network routed, open
`http://localhost:<port>`. Good for authoring and testing.

**From the player box** — the jeopardy shape. The player container is on the same
network, so the challenge is reachable by service name:

```bash
wget -qO- http://challenge:8080/
```

No published port needed, and the challenge stays unreachable from outside the
lab. Requires `CYBERFORGE_DOCKER_EXEC_ENABLED=true` to get a terminal in the
browser; it is off by default and every command is audited.

---

## Where to go next

`python:3.12-alpine` was chosen because it is small and needs no dependency
install. Real challenges often need packages:

```dockerfile
FROM python:3.12-alpine
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt   # cached unless requirements change
COPY app/ .
USER nobody
CMD ["python", "-u", "server.py"]
```

For a vulnerable-by-design target, the same structure holds — an old base image,
a deliberately flawed app, and the flag injected at runtime rather than baked in.
Keep the flag in an environment variable so one image serves many events.
