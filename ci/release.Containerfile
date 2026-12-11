# The release-builder image: the release tier's compiler, apart from the oracle image, which holds reference
# binaries only (ci/oracle.Containerfile). It stands on the oracle image's base digest and snapshot. It is used only
# to make target/release/warren (tools/release-build); the release leaf and the timing rows run that binary in the
# oracle image.
FROM docker.io/library/ubuntu:24.04@sha256:534baea6a22c03a63003dbc8dbe78fe34bc0d7e595d9a9dc9834884ff530eb55
ARG SNAPSHOT=20261101T000000Z
ARG BUILD_CPUS=0
ENV DEBIAN_FRONTEND=noninteractive
# The image fetches nothing: it is built with no network, from the build context ci/release-inputs/ alone. Every
# .deb it installs is a file of ci/release-inputs.lock, which names each by its size and SHA512 from Ubuntu's signed
# Packages index; ci/release-image has ci/oracle-inputs fetch them into ci/release-inputs/debs/ first. The source
# rewrites stay, as in the oracle image, so the image's apt sources name the snapshot; they fetch nothing. The
# packages asked for were: clang-17 lld-17.
COPY debs/ /pins/debs/
RUN taskset -c "$BUILD_CPUS" sh -eu -c '\
    apt="apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    sed -i -e "s#http://archive.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           -e "s#http://security.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           /etc/apt/sources.list.d/ubuntu.sources; \
    $apt install -y --no-install-recommends --allow-downgrades /pins/debs/*.deb; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb /pins; \
    dpkg-query -W -f "\${Package}=\${Version}\n" | sort > /opt/release-packages.txt'
WORKDIR /work
