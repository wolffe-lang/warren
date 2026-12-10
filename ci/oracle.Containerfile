# The oracle image: reference binaries only, on the unchanged Ubuntu digest
# and snapshot. Package and binary inventories remain exact pins.
FROM docker.io/library/ubuntu:24.04@sha256:534baea6a22c03a63003dbc8dbe78fe34bc0d7e595d9a9dc9834884ff530eb55
ARG SNAPSHOT=20261101T000000Z
ARG BUILD_CPUS=0
ENV DEBIAN_FRONTEND=noninteractive
# The image fetches nothing: it is built with no network. Every .deb it installs
# is a file of ci/oracle-inputs.lock, which names each by its size and SHA512
# from Ubuntu's signed Packages indexes (the snapshot's for versions since
# superseded); ci/oracle-image has ci/oracle-inputs fetch them into
# ci/inputs/debs/ first (the Actions cache, the archive's pool, Launchpad's
# librarian or the snapshot), and no other bytes are taken. The two source
# rewrites stay, so the image's apt sources still name the snapshot, as
# ci/build-network.py requires; they fetch nothing. The packages asked for
# were: ca-certificates xterm xvfb xfonts-base tmux ncurses-bin ncurses-term
# python3 curl git gcc libc6-dev procps util-linux.
COPY ci/inputs/debs/ /pins/debs/
RUN taskset -c "$BUILD_CPUS" sh -eu -c '\
    apt="apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    sed -i -e "s#http://archive.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           -e "s#http://security.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           /etc/apt/sources.list.d/ubuntu.sources; \
    $apt update; \
    $apt install --no-download -y --no-install-recommends --allow-downgrades /pins/debs/*.deb; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb /pins; \
    dpkg-query -W -f "\${Package}=\${Version}\n" | sort > /opt/oracle-packages.txt; \
    for tool in xterm tmux Xvfb infocmp; do \
        path=$(readlink -f "$(command -v "$tool")"); \
        case $tool in xterm) version=$(xterm -version) ;; tmux) version=$(tmux -V) ;; \
            Xvfb) version=$(dpkg-query -W -f "xvfb \${Version}" xvfb) ;; \
            infocmp) version=$(infocmp -V) ;; esac; \
        echo "$tool|$version|$(sha256sum "$path" | cut -d" " -f1)|$path"; \
    done > /opt/oracle-binaries.txt'
ENV LC_ALL=C.UTF-8
WORKDIR /work
