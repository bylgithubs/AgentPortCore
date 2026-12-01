#!/bin/bash
# shellcheck disable=SC2154

# 覆盖 ParadeDB 镜像内置的 /docker-entrypoint-initdb.d/10_bootstrap_paradedb.sh。
#
# 镜像内置版本会在 postgres 库预创建 pg_cron 扩展，并在 postgresql.conf 预设
# cron.database_name = 'postgres'。本项目通过 compose command 追加
# `-c cron.database_name=$POSTGRES_DB` 将 cron 库指向业务库，此时若 postgres 库
# 仍残留 pg_cron 扩展，会触发 "can only create extension in database <db>" 报错，
# 导致 entrypoint 初始化失败。故本定制版移除在 postgres 库创建 pg_cron 的逻辑，
# pg_cron 统一由 scripts/init-postgres.sql 在业务库创建。
#
# 其余 ParadeDB 扩展初始化 / 硬件自动调优逻辑保持与镜像官方版本一致。

# Exit on subcommand errors
set -Eeuo pipefail

# Perform all actions as $POSTGRES_USER
export PGUSER="$POSTGRES_USER"
PDB_TUNE=${PDB_TUNE:-true}

container_memory_mb() {
  local bytes=""

  if [ -r /sys/fs/cgroup/memory.max ]; then
    bytes=$(cat /sys/fs/cgroup/memory.max)
    [ "$bytes" = "max" ] && bytes=""
  elif [ -r /sys/fs/cgroup/memory/memory.limit_in_bytes ]; then
    bytes=$(cat /sys/fs/cgroup/memory/memory.limit_in_bytes)
    [ "$bytes" -ge 10000000000000000 ] && bytes=""
  fi

  if [ -z "$bytes" ]; then
    awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo
  else
    awk "BEGIN {print int($bytes / 1024 / 1024)}"
  fi
}

container_cpu_count() {
  local quota="" period="" cpus=""

  if [ -r /sys/fs/cgroup/cpu.max ]; then
    read -r quota period </sys/fs/cgroup/cpu.max
    [ "$quota" = "max" ] && quota=""
  elif [ -r /sys/fs/cgroup/cpu/cpu.cfs_quota_us ]; then
    quota=$(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us)
    period=$(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us)
    [ "$quota" -lt 0 ] && quota=""
  fi

  if [ -n "$quota" ]; then
    cpus=$(awk "BEGIN {print $quota / $period}")
  else
    cpus=$(nproc)
  fi

  awk -v cpus="$cpus" -v visible_cpus="$(nproc)" 'BEGIN {cpus = cpus > visible_cpus ? visible_cpus : cpus; print (cpus < 1 ? 1 : cpus)}'
}

tune() {
  if [[ "$PDB_TUNE" == "false" ]]; then
    echo "Auto-tuning is disabled, skipping."
    return 0
  fi

  TOTAL_RAM_MB=$(container_memory_mb)
  CPU_COUNT=$(container_cpu_count)

  if [ "$TOTAL_RAM_MB" -lt 512 ]; then
    echo "Available memory is less than 512mb, skipping auto tuning."
    return 0
  fi

  SHARED_BUFFERS_MB=$(awk "BEGIN {s=int($TOTAL_RAM_MB * 0.25); print (s > 16384 ? 16384 : s)}")
  MAX_CONNECTIONS=100
  WORK_MEM_MB=$(awk "BEGIN {w=int(($TOTAL_RAM_MB - $SHARED_BUFFERS_MB) / ($MAX_CONNECTIONS * 3)); print (w < 15 ? 15 : w)}")
  PARALLEL_WORKERS=$(awk "BEGIN {p=int($CPU_COUNT * 5); print (p > 1024 ? 1024 : p)}")

  echo "ParadeDB auto-tune: Writing configuration to $PGDATA/postgresql.conf"
  {
    echo
    echo "# Begin ParadeDB tuning recommendations"
    echo "# Parameters based on auto-detected $CPU_COUNT CPUs and ${TOTAL_RAM_MB}MB RAM"
    printf "%-45s # %s\n" "shared_buffers = '${SHARED_BUFFERS_MB}MB'" "25% of RAM, capped at 16GB"
    printf "%-45s # %s\n" "effective_cache_size = '$(awk "BEGIN {e=int($TOTAL_RAM_MB * 0.75); print (e > 16777215 ? 16777215 : e)}")MB'" "75% of RAM, capped at 16TB"
    printf "%-45s # %s\n" "maintenance_work_mem = '$(awk "BEGIN {m=int($TOTAL_RAM_MB / 16); print (m > 2048 ? 2048 : m)}")MB'" "RAM / 16, capped at 2GB"
    printf "%-45s # %s\n" "work_mem = '${WORK_MEM_MB}MB'" "(RAM - shared_buffers) / (3 * max_connections), at least 15MB"
    printf "%-45s # %s\n" "max_parallel_workers = '$PARALLEL_WORKERS'" "CPUs * 5, capped at 1024"
    printf "%-45s # %s\n" "max_worker_processes = '$(awk "BEGIN {print int($PARALLEL_WORKERS + 8)}")'" "max_parallel_workers + 8"
    printf "%-45s # %s\n" "max_parallel_workers_per_gather = '$(awk "BEGIN {p=int($CPU_COUNT / 2); print (p > 128 ? 128 : (p < 1 ? 1 : p))}")'" "CPUs / 2, between 1 and 128"
    printf "%-45s # %s\n" "max_parallel_maintenance_workers = '$(awk "BEGIN {p=int($CPU_COUNT / 2); print (p > 8 ? 8 : (p < 2 ? 2 : p))}")'" "CPUs / 2, at least 2, at most 8"
    echo "# End ParadeDB tuning recommendations"
  } | tee -a "$PGDATA/postgresql.conf"
}

# pg_cron 统一由 scripts/init-postgres.sql 在业务库 ($POSTGRES_DB) 创建，
# 因为 compose 已通过 -c cron.database_name=$POSTGRES_DB 覆盖 cron 目标库。
initialize() {
  psql -v ON_ERROR_STOP=1 -d "$1" <<-'EOSQL'
    CREATE EXTENSION IF NOT EXISTS vector;
    CREATE EXTENSION IF NOT EXISTS pg_search;
    CREATE EXTENSION IF NOT EXISTS pg_ivm;
    CREATE EXTENSION IF NOT EXISTS postgis;
    CREATE EXTENSION IF NOT EXISTS postgis_topology;
    CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;
    CREATE EXTENSION IF NOT EXISTS postgis_tiger_geocoder;
    CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
EOSQL
}

initialize template1
# paradedb inherits the above extensions because it is created from template1
[ "$POSTGRES_DB" = paradedb ] || psql -d postgres -c 'CREATE DATABASE paradedb'
initialize "$POSTGRES_DB"

# Tune postgresql.conf settings for the available hardware
tune

echo "ParadeDB bootstrap completed!"