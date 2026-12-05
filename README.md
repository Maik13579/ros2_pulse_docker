# ros2_pulse_docker

Monitor ROS 2 topic rates across Docker containers and hosts. A Python agent reads
[ros2_pulse](https://github.com/TanayK07/ros2_pulse) logs on each host and sends them
to a web dashboard over HTTP.

The dashboard shows topics, individual publishers and subscriptions, and a topic
map grouped by host and container. Measurements retain their process, node,
endpoint, and ROS domain identities.

## Host setup

Requirements: Python 3.10+, access to the local Docker socket, and Python 3 inside
monitored containers. The collector uses the Python standard library.

```bash
source /path/to/ros2_pulse_docker/setup.bash
pulse_docker --help
```

Add that `source` command to `~/.bashrc` to make `pulse_docker` and its Bash
completion available in new shells. Completion includes commands, options, and
container, domain, node, and topic names when Docker is available.

## Select containers

Add a label containing the absolute Pulse log directory:

```yaml
labels:
  pulse_docker: /pulse
```

Configure the container entrypoint to create `/pulse`, preload the installed Pulse
library, and set:

```text
ROS_TOPIC_STATS_OUTPUT_DIR=/pulse
ROS_TOPIC_STATS_FORMAT=jsonl
ROS_TOPIC_STATISTICS_PUBLISH_PERIOD=5.0
ROS_TOPIC_STATS_JITTER=0
ROS_PULSE_EMIT_IDLE=1
```

Unset `ROS_TOPIC_STATS_OUTPUT_FILE`. Files must be directly inside the labeled
directory, named `topic_freq.<pid>.log`. Each container can use `/pulse` in its own
writable layer; removing the container removes those logs. Pulse's rotation bounds
individual log files during long runs.

## Inspect from the terminal

```bash
pulse_docker containers
pulse_docker processes
pulse_docker nodes
pulse_docker topics --watch 5
pulse_docker endpoints --domain 42
pulse_docker endpoints --node /planner --topic '/sensors/*' --side recv
pulse_docker nodes --container navigation
pulse_docker snapshot --host-id front-computer > snapshot.json
```

`--container` accepts an exact name or an ID prefix and can be repeated. Node and
topic filters accept quoted globs. `--json` produces structured output;
`--watch SECONDS` with JSON emits one record per refresh. Each command has `--help`.

The CLI also runs directly from a checkout with `python3 -m pulse_docker` or
`python3 /path/to/ros2_pulse_docker/scripts/pulse-fetch`.

## Web dashboard

On the machine hosting the dashboard:

```bash
docker compose up -d --build web
```

Open `http://SERVER:8080`. The web container receives snapshots over HTTP; it does
not require a Docker socket or shared log volumes. For a direct Python launch:

```bash
python3 -m pulse_web --bind 0.0.0.0 --port 8080
```

The dashboard includes:

- Clickable host, container, process, and node navigation in the sidebar.
- Compact count buttons opening host, container, process, node, topic, publisher, and subscriber lists.
- Topic summaries with separate ROS domains, total publish rates, and subscription receive ranges.
- Individual publisher and subscription rows, including repeated subscriptions on
  the same node and topic.
- An expandable topology map grouping hosts, containers, processes, and nodes, with optional connections.
- A topic map opened from the topic list, with publishers and subscribers grouped by host/container and labeled by node/PID.
- Node, process, and container maps showing their subscriptions and publications.
- Host CPU and memory totals from monitored containers, alongside per-container measurements.
- A Warnings view with per-subscription receive-rate deficits and source availability issues.
- Host, domain, topic, and node filtering, freshness indicators, and JSON export.
- Controls to remove offline hosts/containers and reset stored monitoring data.

Maps support wheel zoom, drag-to-pan, fit controls, and browser Back/Forward navigation.
Host list rows open that host's containers; container rows open its processes;
process rows open its nodes. Container and PID filter chips clear each selection.
Node list rows open the node map. Browser Back restores the list and its filters.
Host, Container, and PID toggles control which grouping boxes are drawn across maps.
Nodes with repeated endpoints on the same topic show labeled endpoint slots, with
each arrow attached to its publisher or subscription ID.
Multi-value node and endpoint cells expand in place and preserve their expansion
during updates. The Warnings table wraps long names and combines location and
rate details into compact columns.
Click a node in a topic map or a topic in a node map to follow its connections.
Blue links in topic/node maps indicate inter-process traffic;
purple links indicate intra-process traffic. List columns support sorting, with the subject of each list in its first column.
Topic publish Hz sums `max(inter_hz, intra_hz)` per publisher. Each subscription's
receive Hz adds `inter_hz + intra_hz`, including mixed local and remote deliveries.
Transport-specific values are available in topic-rate tooltips and endpoint maps.
Choosing one domain filters the views and hides repeated domain labels.
Maps fill the right-hand workspace; lists scroll within their available space.

Warning and error deficit thresholds are adjustable beside the domain selector
(10% and 30% by default). A rate issue requires three distinct, complete receive
windows and a deficit exceeding two messages in each window. Publisher rates are
summed within the same domain and topic, using the larger inter/intra rate per
endpoint to avoid double counting. Unknown domains and stale or partial windows
are excluded from rate comparisons. A receive deficit indicates a delivery or
processing difference; it does not identify packet loss by itself.

Issues only filters lists, the sidebar, and topology to affected sources. Topic
maps retain publishers and subscribers for context. Yellow indicates warnings;
red indicates errors. Topology groups inherit the highest severity inside them,
including when collapsed. Host resource totals sum the monitored containers;
incomplete samples and offline hosts display unavailable values.
Highlighted topology nodes open their filtered warning list. Warning buttons on
host, container, and PID boxes open their issues while the box itself expands or
collapses. All warnings clears the selected warning scope.

Each issue has an Ignore control. Ignored issues do not affect active warning
counts, topology colors, or Issues only. Show ignored exposes a Restore control.
Ignore settings are shared by dashboard viewers and kept in server memory;
Reset data or a server restart clears them.

Ignore stale is checked by default. It excludes stale/exited process-data
warnings from the warning list, counts, topology colors, and Issues only;
receive-rate issues, collection errors, and offline hosts remain visible.

When a node name reappears in another process in the same known ROS domain,
older inactive observations are retired from the dashboard. Fresh instances
take precedence; otherwise the most recent observation is kept. Other nodes in
a shared process remain visible. Distinct live instances and unknown domains
retain their separate identities. PID reuse does not attribute an old log's
nodes or endpoints to the new process.

The server keeps current state in memory. Agents repopulate it after a restart.
Connections use HTTP on the private network, with no sign-in.

## Send data from each host

```bash
pulse_docker agent --server http://SERVER:8080 --host-id front-computer --resources
```

Assign each host a distinct, stable `--host-id`. The agent collects every five
seconds and sends one complete host snapshot to `POST /api/v1/snapshots`.
`--interval` changes the reporting interval; `--once` sends one snapshot and exits.
`--resources` adds cached CPU and memory measurements every ten seconds. CPU is
calculated from counter deltas, so its first sample is unavailable. CPU may exceed
100% across multiple cores; reported memory excludes inactive file cache.
`PULSE_DOCKER_RESOURCES=1` enables the same option through the environment.

The agent discovers labeled containers on each cycle. With no selected containers
it sends an empty snapshot. Docker and server outages are retried automatically;
failed uploads are replaced by the next snapshot. Repeated errors are rate-limited
in text logs. Collection errors remain visible in the dashboard.

The server accepts increasing sequence numbers within each agent session and
replaces previous host state. Re-reading or re-sending a source record preserves
its measured age. Offline hosts and stale process windows are marked separately
from measured zero Hz.

## Start the agent automatically

A systemd service is provided in `deploy/pulse-docker-agent.service`.

1. Set its `WorkingDirectory` to the repository checkout on the host.
2. Copy `deploy/agent.env.example` to `/etc/default/pulse-docker` and set the server
   URL and a distinct host ID.
3. Install and enable the service:

```bash
sudo install -m 644 deploy/pulse-docker-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pulse-docker-agent
journalctl -u pulse-docker-agent -f
```

The service starts at boot and restarts the agent if it exits. The agent continues
running while Docker, monitored containers, or the web server are unavailable.

## Data model

`pulse_docker/` contains the CLI, Docker reader, and host agent. `pulse_web/`
contains the HTTP server and browser assets. The server exposes current state at
`GET /api/v1/state` and health at `GET /healthz`.

Each process identity includes the host, full container ID, container start time,
PID, and process start ticks. Pulse endpoint IDs are scoped to that process.
Compose project, service, and replica labels provide logical grouping; optional
`pulse_docker.project` and `pulse_docker.service` labels override project/service.

ROS domains come only from the Pulse JSON. Missing domains stay unknown, including
processes spanning multiple domains. Unknown-domain topics stay separate per
process.

Topic summaries sum fresh publisher rates within each transport path and show the
range of individual subscriber rates. Inter/intra publish paths can overlap and
remain separate. Graph edges represent observed endpoint membership on a topic,
not per-message publisher-to-subscriber delivery.

Readers fetch the latest complete record from bounded file tails, using one short
Docker exec per selected container. Defaults are four concurrent readers, a 1 MiB
read limit per file, and a five-second timeout per Docker request. CLI options
`--workers`, `--read-limit`, and `--timeout` adjust these values.
Graphviz runs in a browser Web Worker using the bundled Viz.js renderer; layout is
reused while graph structure and labels remain unchanged. `--socket` or a
local `unix://` `DOCKER_HOST` selects the Docker socket.

One-shot listing exit codes are `0` for success, `1` for partial read errors, `2`
for fatal errors, and `130` for Ctrl-C. Diagnostics go to stderr, preserving JSON
on stdout.
