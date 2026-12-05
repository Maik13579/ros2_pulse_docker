#!/usr/bin/env bash
# Source this file to add the CLI and Bash completion to the current shell.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    printf '%s\n' 'Use: source /path/to/ros2_pulse_docker/setup.bash' >&2
    exit 1
fi

_PULSE_DOCKER_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
case ":${PATH}:" in
    *":${_PULSE_DOCKER_ROOT}/scripts:"*) ;;
    *) export PATH="${_PULSE_DOCKER_ROOT}/scripts:${PATH}" ;;
esac

_pulse_docker_complete() {
    local current="${COMP_WORDS[COMP_CWORD]}"
    local previous="${COMP_WORDS[COMP_CWORD-1]}"
    local command="${COMP_WORDS[1]:-}" listing="" field=""
    COMPREPLY=()
    if (( COMP_CWORD == 1 )); then
        mapfile -t COMPREPLY < <(compgen -W 'containers processes nodes topics endpoints snapshot agent' -- "$current")
        return
    fi
    case "$previous" in
        --container) listing=containers; field=container ;;
        --node) listing=nodes; field=node ;;
        --topic) listing=topics; field=topic ;;
        --domain) listing=processes; field=domain_id ;;
        --side) mapfile -t COMPREPLY < <(compgen -W 'pub recv' -- "$current"); return ;;
        --socket) mapfile -t COMPREPLY < <(compgen -f -- "$current"); return ;;
        --server) mapfile -t COMPREPLY < <(compgen -W "${PULSE_DOCKER_SERVER:-http://localhost:8080}" -- "$current"); return ;;
        --interval|--watch|--timeout) mapfile -t COMPREPLY < <(compgen -W '1 2 5 10 30' -- "$current"); return ;;
        --host-id|--workers|--read-limit) return ;;
    esac
    if [[ -n "$listing" ]]; then
        mapfile -t COMPREPLY < <(
            pulse_docker "$listing" --json --timeout 1 2>/dev/null |
            python3 -c 'import json,sys
try:
    rows=json.load(sys.stdin)
    values={str(row[sys.argv[1]]) for row in rows if row.get(sys.argv[1]) is not None}
    print("\n".join(sorted(v for v in values if v.startswith(sys.argv[2]))))
except (ValueError, KeyError, TypeError):
    pass' "$field" "$current"
        )
        return
    fi
    local flags='--help --socket --host-id --container --timeout --workers --read-limit --json --resources'
    if [[ "$command" == agent ]]; then
        flags+=' --server --interval --once'
    else
        flags+=' --watch'
    fi
    case "$command" in processes|nodes|topics|endpoints) flags+=' --domain' ;; esac
    case "$command" in nodes|topics|endpoints) flags+=' --node --topic' ;; esac
    [[ "$command" == endpoints ]] && flags+=' --side'
    mapfile -t COMPREPLY < <(compgen -W "$flags" -- "$current")
}
complete -F _pulse_docker_complete pulse_docker pulse-fetch pulse-docker
