# Opening an Omnistat database

```bash
DB=$(realpath /path/to/database)   # the root: the directory that contains data/
```

Pass this root to `-storageDataPath`, never its `data/` subdirectory. If `ls "$DB"` shows `big/` and `small/`, you are inside `data/`: use its parent.

## 1. Reuse an instance already serving it

```bash
ps -eo pid,user,args | grep '[s]torageDataPath'   # every instance, with its directory and port
docker ps 2>/dev/null                              # containers too; check their mounts with docker inspect
```

If an instance already serves `$DB`, use its port (from `-httpListenAddr`, 8428 if absent, or the container's port mapping) and go to step 4. Do not start a second one: VictoriaMetrics locks the directory, so a second instance fails with `cannot acquire lock on file ... flock.lock`.

If that instance runs without a long `-retentionPeriod` (the default is one month), older data is hidden and may already be deleted: tell the user at once. If you started it yourself, restart it with `-retentionPeriod=100y`.

## 2. Choose a port

```bash
ss -ltn | grep -E ':(9090|8428) '
```

Use `PORT=9090` if it is free. `omnistat-usermode` and every Omnistat config's `prometheus_url` use 9090, so the tools need no extra options there. Otherwise use `PORT=8428` or any other free port. Leave whatever holds a busy port running.

## 3. Start VictoriaMetrics

If you have no `victoria-metrics-prod` binary, download one (on ARM, use `linux-arm64`):

```bash
V=$(curl -s https://api.github.com/repos/VictoriaMetrics/VictoriaMetrics/releases/latest | grep -m1 '"tag_name"' | cut -d'"' -f4)
curl -sL https://github.com/VictoriaMetrics/VictoriaMetrics/releases/download/$V/victoria-metrics-linux-amd64-$V.tar.gz | tar xz
```

Start it in the background and save its PID and log:

```bash
nohup ./victoria-metrics-prod -storageDataPath="$DB" -httpListenAddr=:$PORT \
  -retentionPeriod=100y -search.maxPointsPerTimeseries=90000 > victoria.log 2>&1 &
echo $! > victoria.pid
```

- Always pass `-retentionPeriod=100y`. With the one-month default, older data disappears from queries and VictoriaMetrics deletes it permanently.
- Always pass `-search.maxPointsPerTimeseries=90000`. `omnistat-inspect` reads at the sampling interval up to 90,000 points per series (25 h at 1 s sampling) and at a coarser step beyond; the default cap of 30,000 rejects its queries on jobs over 30,000 samples per node. For full resolution on a longer job, if you started this VictoriaMetrics, restart it with a value above the job's duration ÷ sampling interval (each query then uses more memory) and rerun `omnistat-inspect` with `--interval <sampling interval>`.
- If it exits, read `victoria.log`. A lock error means another instance already serves `$DB` (step 1). A permission error means it needs write access to `$DB`: copy a read-only archive to a writable location and serve the copy.

## 4. Verify

Use a range query over a wide time window. Instant queries only look at "now".

```bash
curl -s "http://localhost:$PORT/api/v1/label/jobid/values?start=1577836800&end=1893456000"   # 2020 to 2030
```

It should list job IDs. If nothing answers, wait a few seconds (large databases and shared file systems take time to open), then read `victoria.log`. If the list is empty, check that `-storageDataPath` is the root and not `data/`, and the retention note in step 1.

## 5. Tell the user

Give the URL, `http://localhost:$PORT`, and say whether you started the instance (and where `victoria.pid` is) or reused one. On a port other than 9090, point the tools at it:

- `omnistat-inspect --tsdb-url http://localhost:$PORT ...`
- `omnistat-query --configfile query.cfg ...`, where `query.cfg` contains:
  ```ini
  [omnistat.query]
  prometheus_url = http://localhost:<port>
  ```

## Stopping

Never stop or kill an instance you did not start, and that includes one you reused: the one on 9090 may be a live `omnistat-usermode` server. Never `pkill` or `killall` VictoriaMetrics, whether by name or by directory. Stop only your own instance, with `kill $(cat victoria.pid)`, or `docker stop <name>` for a container you started.
