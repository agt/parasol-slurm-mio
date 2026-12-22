# Job side: the stock Slurm tree for /opt/k8s-support/slurm.
# NOT RUN YET: there was no Docker where this was written. The script in it was run from start to end in an ubuntu:20.04 pod, as an ordinary
# user; as root it takes the same packages from "apt-get install" instead of unpacking them, and that branch has not been run.
#
#   docker build -t slurm-tree:26.11.1 .
#
# The last stage holds nothing but /support/slurm. It is not an image to start, it is a place to copy from. In the Dockerfile of the k8s-support image:
#
#   COPY --from=slurm-tree:26.11.1 /support/slurm /support/slurm
#
# The init container of launch.sh's pods ("cp -r /support/* /tmp/k8s-support") then brings it to /opt/k8s-support/slurm in every pod. The commands
# that users type go the same way: README.md, "Use".

# The oldest glibc that the course images have (2.31). What is built here also runs on newer systems; the other way round it does not.
FROM ubuntu:20.04 AS build
COPY build-slurm.sh libjwt-base64.h /recipe/
COPY patches /recipe/patches/
RUN bash /recipe/build-slurm.sh --work /work --out /out --variant stock \
 && mkdir /support && mv /out/slurm-26.11.1 /support/slurm && rm -rf /work

FROM scratch
COPY --from=build /support/ /support/
