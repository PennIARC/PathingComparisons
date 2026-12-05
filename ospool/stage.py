"""Builds an OSPool job folder (from OSPoolTesting/templates/python-job) that runs a tasks.jsonl in N 1-CPU jobs.

    python3 ospool/stage.py JOB_NAME TASKS_JSONL JOBS [--image btb-py313-v1.sif] [--budget 840]

Copies the sim's modules, ospool/runner.py and the tasks file into
../../OSPoolTesting/jobs/JOB_NAME/, fills in the template, and prints the
local checks. The folder must not exist yet: a changed job gets a new name.
"""
import argparse
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OSPOOL = os.path.normpath(os.path.join(REPO, "..", "..", "OSPoolTesting"))
MODULES = ["algs.py", "Sim.py", "Drones.py", "Grid.py", "clearance.py", "benchmark.py", "palette.py", "prunesweep.py", "cuthunt.py",
           "detection.py", "comms.py", "driftbelief.py", "walker.py"]
PACKAGES = "numpy==2.5.5 scipy==1.18.1"  # the versions in the project's .venv

ENV_DEF = f"""Bootstrap: docker
From: python:3.13-slim

%post
    pip install --no-cache-dir {PACKAGES}
"""

RUN_SH = """#!/bin/bash
# Runs INSIDE the container on the execute point, in the job's scratch dir.
# $1 = tag (unique per job, from params.txt); remaining args are passed to the script.
# The script must write everything worth keeping into ./outputs/ ; this wrapper packs that
# folder into outputs_<tag>.tar.gz, which HTCondor returns (and remaps into results/).
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
tag="$1"; shift
mkdir -p outputs
echo "tag=$tag host=$(hostname) start=$(date -u +%FT%TZ) OMP_NUM_THREADS=${OMP_NUM_THREADS:-unset}"
python3 -c "import platform, json; open('outputs/env.json', 'w').write(json.dumps({'cpu': platform.processor()}))" || true
grep -m1 'model name' /proc/cpuinfo || true
python3 -u runner.py "$@"
rc=$?
python3 -c "import shutil, sys; shutil.make_archive(sys.argv[1], 'gztar', 'outputs')" "outputs_${tag}"
echo "tag=$tag exit=$rc end=$(date -u +%FT%TZ)"
exit $rc
"""

JOB_SUB = """# BetterThanBous sweep: {jobs} jobs x 1 CPU, each runs every {jobs}th line of tasks.jsonl for at most {budget} s.
# Built by BetterThanBous/ospool/stage.py from templates/python-job (pattern verified by probe T2).
universe        = container
container_image = osdf:///ospool/ap40/data/pranav.gupta/images/{image}

executable = run.sh
arguments  = $(tag) tasks.jsonl $(index) {jobs} --budget {budget}

transfer_input_files   = runner.py, {modules}, tasks.jsonl
transfer_output_remaps = "outputs_$(tag).tar.gz = results/outputs_$(tag).tar.gz"

log    = logs/job_$(Cluster)_$(Process).log
output = logs/job_$(Cluster)_$(Process).out
error  = logs/job_$(Cluster)_$(Process).err

+JobDurationCategory = "Medium"
request_cpus   = 1
request_memory = 512MB
request_disk   = 1GB
# Exclude Montana's Tempest site (runFindings/README.md lesson 1) and CPUs older than x86-64-v2: numpy 2.x crashed with
# SIGILL (exit 132) on AMD Opteron 6172 slots in btb-morris-v2. No comment after a value: HTCondor parses it as part of it.
# MSU-DataMachine's acm-0xx hosts caused most of the OSDF TLS-certificate holds (runFindings/README.md lesson 22).
requirements = (GLIDEIN_ResourceName =!= "MTState-Tempest-CE1") && (GLIDEIN_Site =!= "MSU-DataMachine") && (Microarch =?= "x86_64-v2" || Microarch =?= "x86_64-v3" || Microarch =?= "x86_64-v4")

# Input-transfer holds (code 13) from execution points that can't verify the OSDF caches' TLS certificates were seen at
# several sites (MSU-DataMachine, CHTC-Spark); release them after 5 min so they match elsewhere. Not yet verified.
periodic_release = (HoldReasonCode == 13) && ((time() - EnteredCurrentStatus) > 300)

queue tag, index from {params}
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name")
    parser.add_argument("tasks")
    parser.add_argument("jobs", type=int)
    parser.add_argument("--image", default="btb-py313-v1.sif")
    parser.add_argument("--budget", type=int, default=840)
    parser.add_argument("--smoke", type=int, default=3, help="also write smoke.sub running the first N jobs")
    args = parser.parse_args()
    folder = os.path.join(OSPOOL, "jobs", args.name)
    os.makedirs(folder)
    for m in MODULES:
        shutil.copy(os.path.join(REPO, m), folder)
    shutil.copy(os.path.join(HERE, "runner.py"), folder)
    tasksName = "tasks.jsonl.gz" if args.tasks.endswith(".gz") else "tasks.jsonl"
    shutil.copy(args.tasks, os.path.join(folder, tasksName))
    open(os.path.join(folder, "env.def"), "w").write(ENV_DEF)
    open(os.path.join(folder, "run.sh"), "w").write(RUN_SH)
    os.chmod(os.path.join(folder, "run.sh"), 0o755)
    for sub, params, count in (("job.sub", "params.txt", args.jobs), ("smoke.sub", "params_smoke.txt", args.smoke)):
        with open(os.path.join(folder, params), "w") as f:
            for i in range(count):
                f.write(f"{'s' if sub == 'smoke.sub' else 'j'}{i:04d}, {i}\n")
        open(os.path.join(folder, sub), "w").write(JOB_SUB.format(jobs=args.jobs, budget=args.budget, image=args.image,
                                                                  modules=", ".join(MODULES), params=params).replace("tasks.jsonl", tasksName))
    print(f"staged {folder}")
    subprocess.run(f"grep -n '@@' {folder}/* ; bash -n {folder}/run.sh && python3 -m py_compile {folder}/*.py && echo checks ok; "
                   f"rm -rf {folder}/__pycache__", shell=True)
