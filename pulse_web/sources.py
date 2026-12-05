"""Retire older node observations without merging active endpoint owners."""

from collections import defaultdict


def node_names(window):
    values = list(window.get("nodes", [])) + [endpoint.get("node") for endpoint in window["endpoints"]]
    return {value for value in values if isinstance(value, str) and value}


def retire_old_nodes(hosts, retired):
    groups = defaultdict(list)
    present = set()
    for host in hosts:
        for container in host["snapshot"]["containers"]:
            for process in container["processes"]:
                window = process["window"]
                domain = window.get("domain_id")
                if domain is None:
                    continue  # An unknown domain cannot establish node identity across sources.
                for name in node_names(window):
                    key = (process["source_id"], domain, name)
                    present.add(key)
                    groups[domain, name].append((key, process))
    retired.intersection_update(present)
    for observations in groups.values():
        candidates = [(key, process) for key, process in observations if key not in retired]
        active = {key for key, process in candidates if process["status"] == "live"}
        if active:
            retired.update(key for key, _ in candidates if key not in active)
        elif len(candidates) > 1:
            latest = min(candidates, key=lambda item: item[1]["age_s"])[0]
            retired.update(key for key, _ in candidates if key != latest)

    for host in hosts:
        for container in host["snapshot"]["containers"]:
            processes = []
            for process in container["processes"]:
                window = process["window"]
                removed = {name for name in node_names(window)
                           if (process["source_id"], window.get("domain_id"), name) in retired}
                if removed:
                    window["nodes"] = [name for name in window.get("nodes", []) if name not in removed]
                    window["endpoints"] = [endpoint for endpoint in window["endpoints"]
                                           if endpoint.get("node") not in removed]
                    if not node_names(window) and not window["endpoints"]:
                        continue
                processes.append(process)
            container["processes"] = processes
