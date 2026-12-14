#!/bin/bash
#SBATCH -J train
#SBATCH -N 64
#SBATCH --gpus-per-node=8
#SBATCH --ntasks-per-node=8
#SBATCH -t 04:00:00
#SBATCH -o train-%j.out

module load rocm

export OMP_NUM_THREADS=7

srun --ntasks-per-node=8 --gpus-per-task=1 --cpu-bind=closest \
    ./train --config configs/base.yaml --steps 50000 --checkpoint-dir checkpoints
