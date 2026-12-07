# Site notes

Contents:
1. [Lux](#lux) (AMD Instinct MI355X, 8 GPUs per node, SLURM)
   - [Settings for the job script](#settings-for-the-job-script)
   - [Application modules](#application-modules)
2. [Frontier](#frontier) (ORNL, MI250X, SLURM)
3. [Tuolumne](#tuolumne) (LLNL, Flux)
4. [Any other SLURM cluster](#any-other-slurm-cluster)

## Lux

Nodes have 8 MI355X GPUs. Every job must name a partition and request GPUs (`-p batch` and `--gpus-per-node`, or `--gpus` / `--gpus-per-task`), or submission is rejected. Give a project with `-A`: the site's database path uses `SLURM_JOB_ACCOUNT`.

**Omnistat comes from a module:**

```bash
ml use /sw/lux/amdsw/modulefiles
ml omnistat/1.16.0
```

It puts `omnistat-usermode`, `omnistat-query` and the other commands on `PATH`, sets `OMNISTAT_DIR`, and sets `OMNISTAT_CONFIG` to the site's `omnistat.lux`. The module includes the counter module, so counters work without a build of your own. If `ml` is not found inside a batch script, start the script with `#!/bin/bash -l`.

With 1.16.0, use this module rather than `omnistat-wrapper`, and run the commands directly. The Lux documentation's examples translate as: `${OMNISTAT_WRAPPER} usermode ...` becomes `omnistat-usermode ...`, and `${OMNISTAT_WRAPPER} query ...` becomes `omnistat-query ...`.

**Module versions.** `omnistat/1.16.0` supports every level. `omnistat/1.15.0` supports basic telemetry and counters (with its own `build-count` library). `omnistat/1.14.0` supports basic telemetry; its site config sets `job_detection_file` to `%(XDG_RUNTIME_DIR)s/omni_rmsjobinfo`, which the exporters cannot expand, so add the per-user job-info lines from [troubleshooting.md](troubleshooting.md#startup) on the template's config-edit line.

**Site config** (`omnistat.lux`): ROCm SMI (`enable_rocm_smi = True`, `enable_amd_smi = False`) with `rocm_path = /opt/rocm-7.14.0`; `allowed_ips = 127.0.0.1, 0.0.0.0`; `enable_rms = True`; `enable_ras_ecc = False`; collector subtimers on (`omnistat_perf_runtime_seconds` per collector); `enable_proc_io_stats = True`; port counters for the Thor2 NICs; VictoriaMetrics v1.109.0 (`victoria_binary = /sw/lux/amdsw/omnistat/victoria-metrics-linux-amd64-v1.109.0/victoria-metrics-prod`); exporter port 8001; `job_detection_file = /tmp/omni_rmsjobinfo`. Counter profiles: `default`, `hbm`, `flops_gpuid` (3 sets, GPUs 0/3/6, 1/4/7, 2/5), `cache_l1l2_hitrate_gpuid`, `cache_l2_hitrate`. For HBM traffic use `hbm_gpuid` instead of `hbm`: MI355X cannot collect both HBM counters in one set. `omnistat.lux` does not define `hbm_gpuid`: add it on the template's config-edit line as in [counters.md](counters.md#profiles-and-sampling-modes), or `setup` stops the job at that run. All counter and trace switches are off.

**Prebuilt tool libraries** (list them with `ls -d "$OMNISTAT_DIR"/build-*` after loading the module):

| Library | Path | Built against |
|---|---|---|
| counters | `$OMNISTAT_DIR/build-count/libomnistat_count.so` | ROCm 7.2.4 (the only counter build) |
| tracing | `$OMNISTAT_DIR/build-trace-rocm-7.2.4/libomnistat_trace.so` | ROCm 7.2.4 |
| tracing | `$OMNISTAT_DIR/build-trace-rocm-7.14.0/libomnistat_trace.so` | ROCm 7.14.0 |

Validate a counters pass on a short one-node run of the real application first (a few minutes, shortened through the application's own options rather than `APP_LIMIT`), as with any new tier. Pick the trace build for the ROCm runtime the application actually uses. An application from a module with a private ROCm runtime needs the build for that runtime: the `lux-rccl` module's RCCL tests, for example, run on ROCm 7.14.0. Write the path out; the documentation's `build-trace-$(basename ${ROCM_PATH})` only resolves when `ROCM_PATH` is a versioned directory with a matching build, and a missing path aborts the application.

**Storage.** The site default puts the database on Lustre, per job, under `/lustre/orion/<account>/scratch/<user>/omnistat/<jobid>`. Lux `$HOME` lacks `flock`, so never put the database there (moving it there after the job is fine). Node-local `/tmp` also works, if the database is copied to shared storage before the job ends. Put the run directory on Lustre as well: `$HOME` is NFS, and on a 2-node run there only one node's lines survived in the shared `exporter.log`.

### Settings for the job script

```bash
#!/bin/bash -l
#SBATCH -A <project>
#SBATCH -p batch
#SBATCH -N 2
#SBATCH --gpus-per-node=8
#SBATCH -t 00:40:00

ml use /sw/lux/amdsw/modulefiles
ml omnistat/1.16.0
module load rocm/7.14.0   # keep it loaded until teardown; it sets SLURM_MPI_TYPE=pmix (MPICH: srun --mpi=pmi2)

# in the settings block:
SITE_CONFIG=$OMNISTAT_DIR/omnistat/config/omnistat.lux
COUNT_LIB=$OMNISTAT_DIR/build-count/libomnistat_count.so
TRACE_LIB=$OMNISTAT_DIR/build-trace-rocm-7.14.0/libomnistat_trace.so    # or build-trace-rocm-7.2.4: match the application
DB=/lustre/orion/${SLURM_JOB_ACCOUNT:?submit with -A}/scratch/$USER/omnistat/$SLURM_JOB_ID   # the site's default location
RUN_DIR=/lustre/orion/${SLURM_JOB_ACCOUNT}/scratch/$USER/omnistat-run/$SLURM_JOB_ID   # Lustre: $HOME is NFS
```

The counter module in the exporters finds ROCm through the `LD_LIBRARY_PATH` of the shell that runs `--start`, so do not change ROCm modules in the batch shell between `--start` and teardown. Load the application's ROCm and other modules inside the application's subshell instead (next section).

Check on a compute node before the first counters pass: `srun -N1 -n1 cat /proc/sys/kernel/perf_event_paranoid` (want 2 or less). Always run the teardown inside the job. An `salloc` shell on Lux runs on the first compute node, so the template works there unchanged.

### Application modules

Load application-only modules in the template's application subshell, so `omnistat-usermode` and `omnistat-query` keep the environment they started with. Loading `rocm/7.14.0` sets `SLURM_MPI_TYPE=pmix`, so MPICH-built applications need `srun --mpi=pmi2`; otherwise `MPI_Init` fails with `unsupported PMI version PMIx`. The RCCL tests from the `lux-rccl` module, built with MPICH, change two lines of the template's subshell:

```bash
  # Load application-only modules here: becomes
  module use /sw/lux/lux-rccl/modules && module load rccl/2.30.7
  # the application line: srun needs --mpi=pmi2 while rocm/7.14.0 is loaded
  timeout -k 30 "$APP_LIMIT" srun --ntasks-per-node=8 --gpus-per-node=8 --mpi=pmi2 \
    /sw/lux/lux-rccl/build/tests-2.30.7/all_reduce_perf -b 8 -e 128M -f 2 -g 1 2> "$RUN_DIR/app.err"
```

Keep the subshell's other lines as they are in the template.

An application built against the `rocm/7.2.4` module: `module load rocm/7.2.4` as the subshell's first line, and `TRACE_LIB` from `build-trace-rocm-7.2.4`.

## Frontier

ORNL Frontier (MI250X, SLURM), per the site documentation: `ml use /sw/frontier/amdsw/modulefiles; ml omnistat-wrapper`, then `${OMNISTAT_WRAPPER} usermode ...` and `${OMNISTAT_WRAPPER} query ...`. After loading, check the Omnistat version the module provides (`ml avail omnistat`; counters need 1.15, tracing 1.16) and that the wrapper is executable (`test -x "$OMNISTAT_WRAPPER"`). The site config is `omnistat.ornl`: ROCm SMI with `rocm_path = /opt/rocm-7.2.0`, vendor `pm_counters` power collector on, `flops_gpuid` with 2 sets, port 8001, no `job_detection_file` key, the database on Lustre per job (`/lustre/orion/<account>/scratch/<user>/omnistat/<jobid>`). `$HOME` lacks `flock`. Vendor counters index GPUs with an `accel` label that may differ from ROCm's order.

## Tuolumne

LLNL Tuolumne runs Flux, not SLURM, so the SKILL.md template does not apply as is: replace `srun` with `flux run`, `#SBATCH` with `#flux:` directives, and take the job ID from `flux getattr jobid` for `omnistat-query --job`. The module is `ml use /usr/workspace/omnistat-dev/modulefiles/; ml omnistat` (members of the `omnistat-dev` group). The site config `omnistat.llnl` uses port **8002**, so tracing there needs `OMNISTAT_TRACE_ENDPOINT_PORT=8002` in the application's environment. It pins `rocm_path = /opt/rocm-6.4.2`, has no `job_detection_file` key and no `hbm` profile (use `hbm_read` or `hbm_gpuid`), and puts the database under `/p/lustre5/<user>/omnistat/<flux job id>`.

## Any other SLURM cluster

Install as in [install.md](install.md) into a venv on shared storage. Copy `<site-packages>/omnistat/config/omnistat.default` to a base config and fix at least `victoria_binary`, `allowed_ips = 127.0.0.1, 0.0.0.0`, `rocm_path`, `job_detection_file` (a per-user path) and one SMI collector ([install.md](install.md#run-config)). Then validate a basic pass on one node before adding tiers. Site settings to check in a short job before the first full pass:

- ssh between compute nodes blocked (some sites allow it only to nodes of your own job; the exporters need that). Test with `ssh <other node> true` from the job's first node.
- No shared filesystem at the same path on all nodes (venv, config, run directory). The run directory belongs on a parallel filesystem (Lustre, GPFS), not NFS: every node's exporter appends to its `exporter.log`.
- `rocm_path` missing on compute nodes.
- `perf_event_paranoid` above 2 on compute nodes (counters incomplete).
- SLURM's default `--export` (add `srun --export=ALL` if the tool-library variables do not reach the application).
- HTTP proxies: the template sets `no_proxy=localhost,127.0.0.1`; without it `omnistat-query` may send `localhost` through the proxy.
