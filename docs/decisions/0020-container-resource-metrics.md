# ADR 0020: Container CPU and memory metrics from cAdvisor

## Status

Proposed

## Decider

E1 (contract PR required)

## Contract reference

CONTRACT.md section 4 (metric names); section 8 (resource limits)

## Context

The specification (section 3.4) asks VictoriaMetrics to collect CPU and memory next to latency and queue lag. CONTRACT section 4 lists only application metrics, the services expose no process metric, and no scrape job collected CPU or memory.

## Options considered

- Process metrics in each service: three code changes and new contract metrics, and nothing for the data services.
- cAdvisor through the API server proxy: needs the right `nodes/proxy`, which opens the whole kubelet API.
- cAdvisor scraped directly on each kubelet: needs `nodes` and `nodes/metrics` (read only).

## Decision

Proposed (E1 proposal): the job `kubernetes-cadvisor` scrapes the kubelet directly and keeps `container_cpu_usage_seconds_total` and `container_memory_working_set_bytes` of the `chronosml-*` namespaces. The dashboard `chronosml-resources` shows them.

## Consequences

The ClusterRole of VictoriaMetrics also reads nodes and node metrics. The kubelet certificate is not verified, because Kind signs it itself; on another cluster the certificate authority must be configured. Docker Compose has no such metric: `docker stats` replaces it.

## How to change

E1 changes the job in `observability/victoriametrics/scrape-k8s.yml`, the ClusterRole of the chart `chronosml-obs` and this ADR.
