# The oracle image: the reference emulator and the second black box, run only
# as binaries, on Ubuntu 24.04 by digest with its packages from the Ubuntu
# snapshot archive at one instant. warren-oracle.toml binds the base, the
# instant, the package list and each oracle binary's digest.
FROM docker.io/library/ubuntu:24.04@sha256:534baea6a22c03a63003dbc8dbe78fe34bc0d7e595d9a9dc9834884ff530eb55
ARG SNAPSHOT=20261101T000000Z
ARG BUILD_CPUS=0
ENV DEBIAN_FRONTEND=noninteractive
# The snapshot archive sometimes answers 503 or stalls. Each network fetch is
# retried by ci/apt-retry (5 attempts, pauses 30+60+90+120 s) and every
# attempt is bounded by timeout: each index update and the ca-certificates
# fetch 240 s, the package fetch 900 s, each plus 30 s to kill. Worst case
# 3 * (5*270+300) + 5*930+300 = 9900 s (165 min); the last failure names
# itself as a fetch failure (exit 75), never a gate verdict. Packages are
# fetched with --download-only, so a retry keeps what is already fetched, and
# installed with --no-download, which never touches the network. The words,
# the base and the snapshot are as before. ci/oracle-image-test.py holds the
# CI image step's budget to this ladder. (howl 19060c2's shape.)
COPY ci/apt-retry /pins/apt-retry
RUN taskset -c "$BUILD_CPUS" sh -eu -c '\
    apt="apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    sh /pins/apt-retry 5 timeout --kill-after=30 240 $apt -o APT::Update::Error-Mode=any update; \
    sh /pins/apt-retry 5 timeout --kill-after=30 240 $apt install --download-only -y --no-install-recommends ca-certificates; \
    $apt install --no-download -y --no-install-recommends ca-certificates; \
    sed -i -e "s#http://archive.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           -e "s#http://security.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           /etc/apt/sources.list.d/ubuntu.sources; \
    sh /pins/apt-retry 5 timeout --kill-after=30 240 $apt -o APT::Update::Error-Mode=any update; \
    packages="xterm xvfb xfonts-base tmux ncurses-bin ncurses-term python3 curl git gcc libc6-dev procps util-linux"; \
    sh /pins/apt-retry 5 timeout --kill-after=30 900 $apt install --download-only -y --no-install-recommends --allow-downgrades $packages; \
    $apt install --no-download -y --no-install-recommends --allow-downgrades $packages; \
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
