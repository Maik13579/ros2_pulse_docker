# ros2_pulse_docker

Monitor ROS 2 publishers and subscriptions across Docker containers and hosts.
A standard-library Python agent reads [ros2_pulse](https://github.com/TanayK07/ros2_pulse)
JSONL logs and sends current endpoint measurements to a web dashboard.

## Configure monitored containers

Install `ros2_pulse >= 0.9.3` and Python 3 in each ROS container. Its entrypoint
must preload `libros2_pulse.so`, create the output directory, and configure:

```yaml
labels:
  pulse_docker: /pulse
environment:
  ROS_TOPIC_STATS_OUTPUT_DIR: /pulse
  ROS_TOPIC_STATS_FORMAT: jsonl
  ROS_TOPIC_STATISTICS_PUBLISH_PERIOD: "5.0"
  ROS_PULSE_EMIT_IDLE: "1"
```

Unset `ROS_TOPIC_STATS_OUTPUT_FILE`. Logs must be directly inside the labeled
directory as `topic_freq.<pid>.log`. Each container can keep `/pulse` in its own
writable layer; no shared log volume is required.

## Start the dashboard and agents

On the dashboard host:

```bash
docker compose up -d --build web
```

Open `http://SERVER:8080`.

On each Docker host, with Python 3.10+ and access to its Docker socket:

```bash
source /path/to/ros2_pulse_docker/setup.bash
pulse_docker agent --server http://SERVER:8080 --host-id front-computer --resources
```

Use a unique, stable `--host-id` per host. Agents report every five seconds;
`--interval` changes this. `--resources` adds process/container CPU and memory.
For startup at boot, configure `deploy/agent.env.example` and install the provided
`deploy/pulse-docker-agent.service` with its checkout path as `WorkingDirectory`.

## Terminal commands

```bash
pulse_docker containers
pulse_docker processes
pulse_docker nodes
pulse_docker topics --watch 5
pulse_docker endpoints --domain 42 --node /planner --topic '/sensors/*' --side recv
```

Use `--container NAME`, `--json`, or `--help` for filtering and output options.
Sourcing `setup.bash` also enables Bash completion.

## Dashboard behavior

- Inspect hosts, containers, processes, nodes, topics, and individual endpoints.
  Click entries to open maps; browser Back restores the previous view.
- Topic publication rates sum `max(inter_hz, intra_hz)` per publisher. Each
  subscription receives at `inter_hz + intra_hz`. ROS domains stay separate.
- New windows replace endpoint membership, including when a component unloads
  inside a running process. Pulse can report its final traffic window first.
  Exited processes retain metadata but no longer contribute nodes or endpoints.
- Existing zero-Hz endpoints remain visible. A stale measurement does not prove
  destruction; **Running only**, **Hide 0 Hz**, and **Ignore stale** control visibility.
- Configure expected rates in **Expected Rates**; settings persist in
  `config/expected_rates.yaml`. Rate warnings require three complete windows.

The server stores current observations in memory; agents repopulate them after
restart. Collection uses bounded log tails and one Docker exec per container.
The dashboard uses private-network HTTP without sign-in.

## Tests

```bash
python3 -m unittest discover -s tests
node tests/check_ui.cjs
node tests/check_graphs.cjs
```
