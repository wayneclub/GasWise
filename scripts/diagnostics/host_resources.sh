#!/usr/bin/env bash
# Run manually on the Linux host as the owner. No arguments, environment or
# database URLs are printed. Override POSTGRES_CONTAINER for other deployments.
set -eu
printf '\n== Host ==\n'
uptime
free -m
vmstat 1 5
ps -eo pid,comm,rss --sort=-rss | head -n 16
printf '\n== Containers ==\n'
docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'
docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.BlockIO}}\t{{.PIDs}}'
printf '\n== Limits and current Docker log size ==\n'
for container in $(docker ps -aq); do
    docker inspect --format '{{.Name}} restarts={{.RestartCount}} memory_bytes={{.HostConfig.Memory}} nano_cpus={{.HostConfig.NanoCpus}} quota={{.HostConfig.CpuQuota}} period={{.HostConfig.CpuPeriod}} log_driver={{.HostConfig.LogConfig.Type}}' "$container"
    log_path=$(docker inspect --format '{{.LogPath}}' "$container")
    if [[ -n "$log_path" && -r "$log_path" ]]; then
        stat --format='active_log_bytes=%s' -- "$log_path"
    else
        printf 'active_log_bytes=unavailable\n'
    fi
done
printf '\n== PostgreSQL ==\n'
docker exec "${POSTGRES_CONTAINER:-postgres}" sh -c '
    exec psql -X -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-postgres}" -c "
        SELECT datname, numbackends AS connections, pg_database_size(datname) AS bytes
        FROM pg_stat_database WHERE datname IS NOT NULL ORDER BY bytes DESC"
'
