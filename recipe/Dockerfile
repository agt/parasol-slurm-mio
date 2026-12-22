# The Slurm for all pods, as a tree for /opt/k8s-support/slurm: the heads, the shells and the jobs use the same one.
# NOT RUN YET: there was no Docker where this was written. The script in it was run from start to end in an ubuntu:20.04 pod, as an ordinary
# user, and later as root in an Ubuntu 20.04 without Docker.
#
#   docker build -t slurm-tree:26.11.1 .
#
# The last stage holds nothing but /support/slurm. It is not an image to start, it is a place to copy from. In the Dockerfile of the k8s-support image:
#
#   COPY --from=slurm-tree:26.11.1 /support/slurm /support/slurm
#
# The init container of launch.sh's pods ("cp -r /support/* /tmp/k8s-support") then brings it to /opt/k8s-support/slurm in every pod.

# The oldest glibc that the course images have (2.31). What is built here also runs on newer systems; the other way round it does not.
FROM ubuntu:20.04 AS build
COPY build-slurm.sh libjwt-base64.h /recipe/
COPY patches /recipe/patches/
RUN bash /recipe/build-slurm.sh --work /work --out /out \
 && mkdir /support && mv /out/slurm-26.11.1 /support/slurm && rm -rf /work

FROM scratch
COPY --from=build /support/ /support/
